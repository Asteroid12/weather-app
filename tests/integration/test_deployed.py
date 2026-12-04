"""Checks against the deployed stack. Run: pytest -m integration -v"""
import socket

import pytest
import requests

from deploy.ops import wait_healthy
from tests.integration.conftest import fresh_request, post_report

pytestmark = pytest.mark.integration


def test_both_tiers_are_healthy(project, clients, outputs):
    assert wait_healthy(clients, outputs["target_groups"], project.int("INSTANCES_PER_TIER"),
                        timeout=600) is not None


def test_health_endpoints_through_the_alb(urls):
    assert requests.get(f"{urls['advisor']}/health", timeout=10).json()["service"] == "advisor"
    assert requests.get(f"{urls['data']}/health", timeout=10).json()["service"] == "weather-data"


def test_new_report_then_saved_report(project, urls):
    zip_code, date = fresh_request(0)
    status, report, first = post_report(urls["advisor"], zip_code, date, project["SES_SENDER"])
    assert status == 200, report
    for period in report["periods"].values():
        if period["status"] == "ok":
            assert set(period["items"]) == {"temperature", "wind", "visibility", "uv", "humidity", "rain", "snow"}
    assert report["advice_source"] in ("gemini", "fallback")
    assert set(report["advice"]) == {p for p, d in report["periods"].items() if d["status"] == "ok"}
    status, again, second = post_report(urls["advisor"], zip_code, date, project["SES_SENDER"])
    assert status == 200 and again["saved"] is True
    print(f"\nnew report {first:.2f}s (target < 20 s), saved report {second:.3f}s (target < 3 s), "
          f"advice from {report['advice_source']}")
    assert first < 20 and second < 3


@pytest.mark.parametrize("zip_code,status,field", [("M5V 3L9", 400, "zip"), ("1234", 400, "zip"),
                                                   ("00000", 404, None)])
def test_bad_input(project, urls, zip_code, status, field):
    _, date = fresh_request(0)
    code, body, _ = post_report(urls["advisor"], zip_code, date, project["SES_SENDER"])
    assert code == status
    if field:
        assert body["errors"][0]["field"] == field and "US locations only" in body["errors"][0]["message"]
    else:
        assert body["message"] == "ZIP code not found."


def test_email_to_the_verified_sender(project, clients, urls):
    sender = project["SES_SENDER"]
    if not clients.sesv2.get_email_identity(EmailIdentity=sender).get("VerifiedForSendingStatus"):
        pytest.skip("the sender address is not verified yet")
    zip_code, date = fresh_request(1)
    _, report, _ = post_report(urls["advisor"], zip_code, date, sender)
    response = requests.post(f"{urls['advisor']}/api/email", timeout=30,
                             json={"report_key": report["report_key"], "email": sender})
    assert response.status_code == 200 and response.json()["state"] == "sent"


def test_app_port_is_reachable_only_through_the_alb(project, clients, urls):
    reservations = clients.ec2.describe_instances(Filters=[
        {"Name": "tag:Project", "Values": [project.prefix]},
        {"Name": "instance-state-name", "Values": ["running"]}])["Reservations"]
    ips = [i["PublicIpAddress"] for r in reservations for i in r["Instances"] if i.get("PublicIpAddress")]
    assert ips
    for ip in ips:
        with socket.socket() as s:
            s.settimeout(5)
            assert s.connect_ex((ip, project.int("APP_PORT"))) != 0, f"{ip} answered directly"
    assert requests.get(f"{urls['advisor']}/health", timeout=10).status_code == 200


def _arns(project, account):
    r, p = project.region, project.prefix
    return {
        "facts_table": f"arn:aws:dynamodb:{r}:{account}:table/{project.table('data')}",
        "advisor_table": f"arn:aws:dynamodb:{r}:{account}:table/{project.table('advisor')}",
        "gemini_param": f"arn:aws:ssm:{r}:{account}:parameter{project.gemini_param}",
        "other_param": f"arn:aws:ssm:{r}:{account}:parameter/{p}/something-else",
        "sender_identity": f"arn:aws:ses:{r}:{account}:identity/{project['SES_SENDER']}",
        "data_code": f"arn:aws:s3:::{project.bucket(account)}/data/app.zip",
        "advisor_code": f"arn:aws:s3:::{project.bucket(account)}/advisor/app.zip",
    }


CASES = [
    ("data", "dynamodb:GetItem", "facts_table", True),
    ("data", "dynamodb:GetItem", "advisor_table", False),
    ("data", "ssm:GetParameter", "gemini_param", False),
    ("data", "ses:SendEmail", "sender_identity", False),
    ("data", "s3:GetObject", "data_code", True),
    ("data", "s3:GetObject", "advisor_code", False),
    ("advisor", "ssm:GetParameter", "gemini_param", True),
    ("advisor", "ssm:GetParameter", "other_param", False),
    ("advisor", "dynamodb:UpdateItem", "advisor_table", True),
    ("advisor", "dynamodb:GetItem", "facts_table", False),
    ("advisor", "ses:SendEmail", "sender_identity", True),
    ("advisor", "s3:GetObject", "data_code", False),
]


@pytest.mark.parametrize("tier,action,resource,allowed", CASES)
def test_roles_are_allowed_and_denied(project, clients, account, tier, action, resource, allowed):
    role_arn = clients.iam.get_role(RoleName=project.role(tier))["Role"]["Arn"]
    result = clients.iam.simulate_principal_policy(
        PolicySourceArn=role_arn, ActionNames=[action],
        ResourceArns=[_arns(project, account)[resource]])["EvaluationResults"][0]["EvalDecision"]
    assert (result == "allowed") == allowed, f"{tier} {action} {resource}: {result}"


def test_instances_require_imdsv2(project, clients):
    reservations = clients.ec2.describe_instances(Filters=[
        {"Name": "tag:Project", "Values": [project.prefix]},
        {"Name": "instance-state-name", "Values": ["running"]}])["Reservations"]
    for instance in (i for r in reservations for i in r["Instances"]):
        assert instance["MetadataOptions"]["HttpTokens"] == "required"


def test_tables_expire_items_and_keep_no_backups(project, clients):
    for tier in ("data", "advisor"):
        table = project.table(tier)
        ttl = clients.dynamodb.describe_time_to_live(TableName=table)["TimeToLiveDescription"]
        assert ttl["TimeToLiveStatus"] in ("ENABLED", "ENABLING") and ttl["AttributeName"] == "expiresAt"
        pitr = clients.dynamodb.describe_continuous_backups(TableName=table)
        assert pitr["ContinuousBackupsDescription"]["PointInTimeRecoveryDescription"]["PointInTimeRecoveryStatus"] == "DISABLED"


def test_code_bucket_is_private(outputs, clients):
    block = clients.s3.get_public_access_block(Bucket=outputs["bucket"])["PublicAccessBlockConfiguration"]
    assert all(block.values())
