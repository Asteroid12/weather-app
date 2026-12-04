"""Break things on purpose against the deployed stack. Run: pytest -m chaos -s"""
import datetime as dt
import time

import pytest
import requests

from deploy.ops import wait_healthy
from tests.integration.conftest import fresh_request, post_report

pytestmark = pytest.mark.chaos


def test_open_meteo_outage_gives_a_degraded_report(project, clients, urls):
    clients.ssm.put_parameter(Name=project.chaos_param, Type="String", Value="open_meteo", Overwrite=True)
    try:
        time.sleep(35)                                   # the data tier rereads the switch every 30 s
        zip_code, date = fresh_request(5)
        status, report, _ = post_report(urls["advisor"], zip_code, date, project["SES_SENDER"])
        assert status == 200
        assert report["sources"]["Open-Meteo"] == "unavailable"
        items = next(p for p in report["periods"].values() if p["status"] == "ok")["items"]
        assert items["visibility"] == {"status": "not_available", "reason": "Open-Meteo unavailable"}
        assert items["temperature"]["status"] == "ok"       # NWS still answers
        print(f"\ndegraded report OK: visibility and UV not available, temperature from {items['temperature']['source']}")
    finally:
        clients.ssm.delete_parameter(Name=project.chaos_param)


def test_gemini_cap_gives_labeled_fallback(project, clients, urls):
    table, day = project.table("advisor"), dt.datetime.now(dt.timezone.utc).date().isoformat()
    key = {"pk": {"S": f"cap#gemini#{day}"}}
    before = clients.dynamodb.get_item(TableName=table, Key=key).get("Item")
    clients.dynamodb.put_item(TableName=table, Item={**key, "n": {"N": project["GEMINI_DAILY_CAP"]},
                                                     "expiresAt": {"N": str(int(time.time()) + 172800)}})
    try:
        zip_code, date = fresh_request(9)
        status, report, _ = post_report(urls["advisor"], zip_code, date, project["SES_SENDER"], gender="man")
        assert status == 200
        assert (report["advice_source"], report["fallback_reason"]) == ("fallback", "daily_cap")
        print("\ncap reached: rule-based advice, labeled as such")
    finally:
        if before:
            clients.dynamodb.put_item(TableName=table, Item=before)
        else:
            clients.dynamodb.delete_item(TableName=table, Key=key)


def test_data_instance_failure_and_recovery(project, clients, outputs, urls):
    count = project.int("INSTANCES_PER_TIER")
    group = clients.autoscaling.describe_auto_scaling_groups(
        AutoScalingGroupNames=[project.asg("data")])["AutoScalingGroups"][0]
    victim = next(i["InstanceId"] for i in group["Instances"] if i["LifecycleState"] == "InService")
    clients.autoscaling.terminate_instance_in_auto_scaling_group(
        InstanceId=victim, ShouldDecrementDesiredCapacity=False)
    started = time.monotonic()

    ok = total = 0
    while time.monotonic() - started < 90:                # what users see while it is replaced
        total += 1
        try:
            ok += requests.get(f"{urls['data']}/health", timeout=3).status_code == 200
        except requests.RequestException:
            pass
        time.sleep(1)

    tg = outputs["target_groups"]["data"]
    gone_at = recovered_at = None
    while time.monotonic() - started < 900:
        targets = clients.elbv2.describe_target_health(TargetGroupArn=tg)["TargetHealthDescriptions"]
        ids = {t["Target"]["Id"]: t["TargetHealth"]["State"] for t in targets}
        if gone_at is None and victim not in ids:
            gone_at = time.monotonic() - started
        healthy_others = [i for i, state in ids.items() if i != victim and state == "healthy"]
        if gone_at is not None and len(healthy_others) >= count:
            recovered_at = time.monotonic() - started
            break
        time.sleep(10)
    print(f"\nterminated {victim}: {ok}/{total} requests succeeded in the first 90 s "
          f"({100 * ok / total:.0f}%), victim left the target group after {gone_at} s, "
          f"full capacity (a new healthy instance) after {recovered_at} s")
    assert recovered_at is not None
    if count == 2:
        assert ok / total >= 0.95, "with two instances per tier the failure should be nearly invisible"
