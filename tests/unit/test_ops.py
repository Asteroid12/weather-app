import datetime as dt
from pathlib import Path

import pytest
from moto import mock_aws

from deploy.clients import Clients
from deploy.config import Project
from deploy.ops import (ask_and_store_key, leftovers, record_end, record_start, session_hours,
                        wait_healthy)
from deploy.resources import create_stack, delete_stack
from tests.unit.test_deploy_pure import VALUES

ROOT = Path(__file__).resolve().parents[2]
UTC = dt.timezone.utc


@pytest.fixture
def env():
    with mock_aws():
        c = Clients.create("us-east-2")
        c.ec2.create_key_pair(KeyName="k")
        ami = c.ec2.describe_images()["Images"][0]["ImageId"]
        yield Project.from_values(VALUES), c, ami


def test_leftovers_before_and_after_delete(env):
    project, c, ami = env
    create_stack(project, c, ROOT, ami=ami, iam_wait=0, sleep=lambda _: None)
    before = leftovers(project, c)
    for kind in ("auto scaling groups", "load balancers", "target groups", "launch templates",
                 "security groups", "tables", "buckets", "parameters", "roles", "instance profiles"):
        assert before[kind], kind
    c.sesv2.create_email_identity(EmailIdentity="someone@example.com")
    delete_stack(project, c, sleep=lambda _: None)
    assert not any(leftovers(project, c).values())     # the kept sender is not a leftover


def test_delete_waits_once_for_everything(env):
    project, c, ami = env
    create_stack(project, c, ROOT, ami=ami, iam_wait=0, sleep=lambda _: None)
    sleeps = []
    delete_stack(project, c, sleep=sleeps.append)
    assert sum(sleeps) == 0                            # moto deletes at once, so no waiting at all


def test_session_log(tmp_path):
    log = tmp_path / "sessions.log"
    t0 = dt.datetime(2026, 11, 18, 10, tzinfo=UTC)
    record_start(log, t0)
    record_start(log, t0 + dt.timedelta(minutes=5))    # a rerun of create does not open a second session
    record_end(log, t0 + dt.timedelta(minutes=90))
    record_end(log, t0 + dt.timedelta(minutes=95))     # a second delete does not close twice
    record_start(log, t0 + dt.timedelta(hours=3))
    assert log.read_text().count("start") == 2 and log.read_text().count("end") == 1
    assert session_hours(log, now=t0 + dt.timedelta(hours=3, minutes=30)) == pytest.approx(2.0)


def test_session_hours_accepts_z_suffix(tmp_path):
    log = tmp_path / "sessions.log"
    log.write_text("start 2026-11-18T03:00:00Z\nend 2026-11-18T04:15:00Z\n")
    assert session_hours(log) == pytest.approx(1.25)


class FakeElb:
    def __init__(self, rounds):
        self.rounds = iter(rounds)

    def describe_target_health(self, TargetGroupArn):
        states = next(self.rounds)[TargetGroupArn]
        return {"TargetHealthDescriptions": [{"TargetHealth": {"State": s}} for s in states]}


class FakeClients:
    def __init__(self, rounds):
        self.elbv2 = FakeElb(rounds)


def test_wait_healthy_counts_healthy_targets():
    rounds = [{"a": [], "b": []},
              {"a": ["initial", "initial"], "b": ["initial", "initial"]},
              {"a": ["healthy", "healthy"], "b": ["healthy", "draining"]},
              {"a": ["healthy", "healthy", "draining"], "b": ["healthy", "healthy"]}]
    ticks = iter(range(0, 100, 15))
    assert wait_healthy(FakeClients(rounds), {"data": "a", "advisor": "b"}, expected=2,
                        sleep=lambda _: None, clock=lambda: next(ticks)) is not None


def test_wait_healthy_times_out():
    rounds = [{"a": ["unhealthy"]}] * 10
    ticks = iter(range(0, 2000, 400))
    assert wait_healthy(FakeClients(rounds), {"data": "a"}, expected=1, timeout=900,
                        sleep=lambda _: None, clock=lambda: next(ticks)) is None


class FakeSsm:
    def __init__(self):
        self.calls = []

    def put_parameter(self, **kwargs):
        self.calls.append(kwargs)


def test_key_is_stored_as_securestring():
    ssm = FakeSsm()
    ask_and_store_key(Project.from_values(VALUES), ssm, prompt=lambda _: "  a-very-long-fake-key-0123456789  ",
                      check=lambda k, m: 200)
    assert ssm.calls[0]["Type"] == "SecureString" and ssm.calls[0]["Value"] == "a-very-long-fake-key-0123456789"


def test_short_key_is_refused():
    ssm = FakeSsm()
    with pytest.raises(SystemExit):
        ask_and_store_key(Project.from_values(VALUES), ssm, prompt=lambda _: "short", check=lambda k, m: 200)
    assert ssm.calls == []


def test_key_rejected_by_google_is_not_stored():
    ssm = FakeSsm()
    with pytest.raises(SystemExit) as err:
        ask_and_store_key(Project.from_values(VALUES), ssm,
                          prompt=lambda _: "a-very-long-fake-key-0123456789a-very-long-fake-key-0123456789",
                          check=lambda k, m: 401)
    assert "401" in str(err.value) and ssm.calls == []


def test_sessions_with_instance_counts(tmp_path):
    from deploy.ops import sessions
    log = tmp_path / "sessions.log"
    t0 = dt.datetime(2026, 11, 18, 10, tzinfo=UTC)
    record_start(log, t0, instances_per_tier=2)
    record_end(log, t0 + dt.timedelta(minutes=30))
    log.write_text(log.read_text() + "start 2026-11-18T12:00:00+00:00\nend 2026-11-18T13:00:00+00:00\n")
    got = sessions(log)
    assert [(round(s["hours"], 2), s["instances_per_tier"]) for s in got] == [(0.5, 2), (1.0, None)]


def test_budget_hourly_cost():
    from budget import hourly_cost
    one, two = hourly_cost(1)["total"], hourly_cost(2)["total"]
    assert 0.05 < one < 0.09 and two > one
