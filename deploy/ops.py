"""Operations helpers: waiting for healthy targets, the session log, the key prompt,
and an independent check that nothing was left behind."""
from __future__ import annotations

import datetime as dt
import getpass
import logging
import time
from pathlib import Path

from .clients import Clients
from .config import Project

log = logging.getLogger("deploy")
UTC = dt.timezone.utc


# ---- healthy targets ---------------------------------------------------------------------
def wait_healthy(c: Clients, target_groups: dict, expected: int, timeout: int = 900, poll: int = 15,
                 sleep=time.sleep, clock=time.monotonic):
    """Seconds until every tier has `expected` healthy targets, or None after `timeout`."""
    start = clock()
    while True:
        states = {tier: [d["TargetHealth"]["State"] for d in
                         c.elbv2.describe_target_health(TargetGroupArn=arn)["TargetHealthDescriptions"]]
                  for tier, arn in target_groups.items()}
        elapsed = clock() - start
        log.info("%4ds  %s", int(elapsed), states)
        if all(s.count("healthy") >= expected for s in states.values()):
            return elapsed
        if elapsed >= timeout:
            return None
        sleep(poll)


# ---- session log (the hours the stack really ran, for budget.py) ----------------------------
def _is_open(path: Path) -> bool:
    lines = path.read_text().split("\n") if path.exists() else []
    lines = [l for l in lines if l.strip()]
    return bool(lines) and lines[-1].startswith("start")


def record_start(path: Path, now: dt.datetime | None = None, instances_per_tier: int | None = None) -> None:
    if not _is_open(path):
        extra = f" n={instances_per_tier}" if instances_per_tier else ""
        with path.open("a") as f:
            f.write(f"start {(now or dt.datetime.now(UTC)).isoformat()}{extra}\n")


def record_end(path: Path, now: dt.datetime | None = None) -> None:
    if _is_open(path):
        with path.open("a") as f:
            f.write(f"end {(now or dt.datetime.now(UTC)).isoformat()}\n")


def sessions(path: Path, now: dt.datetime | None = None) -> list[dict]:
    """Each session as {start, end, hours, instances_per_tier}. An open session runs until now."""
    now = now or dt.datetime.now(UTC)
    out, current = [], None
    for line in (path.read_text().split("\n") if path.exists() else []):
        parts = line.split()
        if len(parts) < 2:
            continue
        moment = dt.datetime.fromisoformat(parts[1].replace("Z", "+00:00"))
        if parts[0] == "start" and current is None:
            n = next((int(x[2:]) for x in parts[2:] if x.startswith("n=")), None)
            current = {"start": moment, "instances_per_tier": n}
        elif parts[0] == "end" and current is not None:
            current.update(end=moment, hours=(moment - current["start"]).total_seconds() / 3600)
            out.append(current)
            current = None
    if current is not None:
        current.update(end=None, hours=(now - current["start"]).total_seconds() / 3600)
        out.append(current)
    return out


def session_hours(path: Path, now: dt.datetime | None = None) -> float:
    """Total hours across all sessions."""
    return sum(s["hours"] for s in sessions(path, now))


# ---- the Gemini key ---------------------------------------------------------------------------
def check_key_with_google(key: str, model: str, timeout: float = 10) -> int:
    """HTTP status from Google for this key. Describing the model uses no generation quota."""
    import requests
    from wx.gemini import GEMINI_API
    try:
        return requests.get(f"{GEMINI_API}/{model}", headers={"x-goog-api-key": key}, timeout=timeout).status_code
    except requests.RequestException:
        return 0


def ask_and_store_key(project: Project, ssm, prompt=getpass.getpass, check=check_key_with_google) -> None:
    """Read the key at a hidden prompt, confirm Google accepts it, then store it as a SecureString.
    Never printed or saved anywhere else."""
    key = prompt("Gemini API key (hidden): ").strip()
    if len(key) < 20 or any(c.isspace() for c in key):
        raise SystemExit("That does not look like a key. Nothing was stored.")
    status = check(key, project["GEMINI_MODEL"])
    if status != 200:
        raise SystemExit(f"Google did not accept that key or model (HTTP {status}). Nothing was stored. "
                         "Copy the key once from AI Studio and try again.")
    ssm.put_parameter(Name=project.gemini_param, Type="SecureString", Value=key, Overwrite=True)
    log.info("Google accepted the key; stored it in %s (%s characters).", project.gemini_param, len(key))


# ---- independent check that nothing is left -----------------------------------------------------
def _pages(client, op, key, **kwargs):
    for page in client.get_paginator(op).paginate(**kwargs):
        yield from page.get(key, [])


def leftovers(project: Project, c: Clients) -> dict:
    """Every resource of this project that still exists, found by name through each
    service's own API (the tagging API can lag by hours after a delete)."""
    p = project.prefix
    starts = lambda names: sorted(n for n in names if n.startswith(p))  # noqa: E731
    sender = project["SES_SENDER"]
    instances = [i["InstanceId"] for r in _pages(c.ec2, "describe_instances", "Reservations", Filters=[
        {"Name": "tag:Project", "Values": [p]},
        {"Name": "instance-state-name", "Values": ["pending", "running", "stopping", "stopped", "shutting-down"]},
    ]) for i in r["Instances"]]
    params = [x["Name"] for x in c.ssm.describe_parameters(ParameterFilters=[
        {"Key": "Name", "Option": "BeginsWith", "Values": [f"/{p}/"]}]).get("Parameters", [])]
    identities = [i["IdentityName"] for i in c.sesv2.list_email_identities().get("EmailIdentities", [])
                  if i.get("IdentityType") == "EMAIL_ADDRESS" and i["IdentityName"] != sender]
    return {
        "instances": instances,
        "auto scaling groups": starts(g["AutoScalingGroupName"] for g in
                                      _pages(c.autoscaling, "describe_auto_scaling_groups", "AutoScalingGroups")),
        "load balancers": starts(l["LoadBalancerName"] for l in
                                 _pages(c.elbv2, "describe_load_balancers", "LoadBalancers")),
        "target groups": starts(t["TargetGroupName"] for t in
                                _pages(c.elbv2, "describe_target_groups", "TargetGroups")),
        "launch templates": starts(t["LaunchTemplateName"] for t in
                                   c.ec2.describe_launch_templates()["LaunchTemplates"]),
        "security groups": starts(g["GroupName"] for g in c.ec2.describe_security_groups()["SecurityGroups"]),
        "tables": starts(c.dynamodb.list_tables()["TableNames"]),
        "buckets": starts(b["Name"] for b in c.s3.list_buckets()["Buckets"]),
        "parameters": params,
        "roles": starts(r["RoleName"] for r in _pages(c.iam, "list_roles", "Roles")),
        "instance profiles": starts(i["InstanceProfileName"] for i in
                                    _pages(c.iam, "list_instance_profiles", "InstanceProfiles")),
        "recipient email addresses": identities,
    }
