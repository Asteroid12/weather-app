from pathlib import Path

from moto import mock_aws

from deploy.clients import Clients
from deploy.config import Project
from deploy.resources import create_stack
from tests.unit.test_deploy_pure import VALUES
from tests.unit.test_facts_service import Clock, FakeFetch
from tiers.data_app import chaos_reader
from wx.facts import NWS, OPEN_METEO
from wx.facts_service import FactsService
from wx.store import MemoryStore

ROOT = Path(__file__).resolve().parents[2]


def service(fixture, off):
    clock = Clock()
    fetch = FakeFetch(fixture)
    return FactsService(fetch, MemoryStore(clock=clock.epoch), "t", clock=clock,
                        disabled=lambda: frozenset(off)), fetch


def test_open_meteo_switched_off(fixture):
    svc, fetch = service(fixture, {"open_meteo"})
    facts = svc.get("60616", "2026-11-16")["facts"]
    assert facts["sources"] == {NWS: "ok", OPEN_METEO: "unavailable"}
    items = facts["periods"]["morning"]["items"]
    assert items["visibility"] == {"status": "not_available", "reason": "Open-Meteo unavailable"}
    assert items["temperature"]["status"] == "ok"
    assert "open_meteo" not in fetch.calls


def test_nws_switched_off(fixture):
    svc, fetch = service(fixture, {"nws"})
    facts = svc.get("60616", "2026-11-16")["facts"]
    assert facts["sources"][NWS] == "unavailable"
    assert not any(c.startswith("nws") for c in fetch.calls)


def test_broken_switch_never_breaks_a_forecast(fixture):
    clock = Clock()

    def broken():
        raise RuntimeError("ssm down")

    svc = FactsService(FakeFetch(fixture), MemoryStore(clock=clock.epoch), "t", clock=clock, disabled=broken)
    assert svc.get("60616", "2026-11-16")["facts"]["sources"] == {NWS: "ok", OPEN_METEO: "ok"}


class FakeSsm:
    def __init__(self, value=None):
        self.value, self.calls = value, 0

    def get_parameter(self, Name):
        self.calls += 1
        if self.value is None:
            raise RuntimeError("ParameterNotFound")
        return {"Parameter": {"Value": self.value}}


def test_chaos_reader_parses_and_caches():
    ssm, now = FakeSsm("open_meteo, nws"), {"t": 0.0}
    read = chaos_reader("/p", "us-east-2", ssm=ssm, clock=lambda: now["t"])
    assert read() == {"open_meteo", "nws"} and read() == {"open_meteo", "nws"}
    assert ssm.calls == 1
    now["t"] = 31
    ssm.value = None                                  # the test removed the switch
    assert read() == frozenset() and ssm.calls == 2


def test_chaos_reader_without_a_parameter_name():
    assert chaos_reader(None, "us-east-2", ssm=FakeSsm("x"))() == frozenset()


def test_target_groups_drain_quickly():
    with mock_aws():
        c = Clients.create("us-east-2")
        c.ec2.create_key_pair(KeyName="k")
        ami = c.ec2.describe_images()["Images"][0]["ImageId"]
        project = Project.from_values(VALUES)
        out = create_stack(project, c, ROOT, ami=ami, iam_wait=0, sleep=lambda _: None)
        for arn in out["target_groups"].values():
            attrs = {a["Key"]: a["Value"] for a in c.elbv2.describe_target_group_attributes(TargetGroupArn=arn)["Attributes"]}
            assert attrs["deregistration_delay.timeout_seconds"] == "30"
