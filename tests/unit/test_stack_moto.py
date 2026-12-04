"""Create and delete the whole stack against moto. No AWS account, no cost."""
import base64
import json
from pathlib import Path

import pytest
from moto import mock_aws

from deploy.clients import Clients
from deploy.config import TIERS, Project
from deploy.resources import PLACEHOLDER, create_stack, delete_stack
from tests.unit.test_deploy_pure import VALUES
from wx.store import DynamoStore

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def env():
    with mock_aws():
        c = Clients.create("us-east-2")
        c.ec2.create_key_pair(KeyName="k")
        ami = c.ec2.describe_images()["Images"][0]["ImageId"]
        yield Project.from_values(VALUES), c, ami


def build(project, c, ami):
    return create_stack(project, c, ROOT, ami=ami, iam_wait=0, sleep=lambda _: None)


def user_data(c, project, tier):
    versions = c.ec2.describe_launch_template_versions(
        LaunchTemplateName=project.launch_template(tier))["LaunchTemplateVersions"]
    latest = max(versions, key=lambda v: v["VersionNumber"])
    return base64.b64decode(latest["LaunchTemplateData"]["UserData"]).decode(), len(versions)


def test_create_builds_everything(env):
    project, c, ami = env
    out = build(project, c, ami)

    for tier in TIERS:
        table = project.table(tier)
        assert c.dynamodb.describe_table(TableName=table)["Table"]["BillingModeSummary"]["BillingMode"] == "PAY_PER_REQUEST"
        ttl = c.dynamodb.describe_time_to_live(TableName=table)["TimeToLiveDescription"]
        assert ttl["AttributeName"] == "expiresAt"
        group = c.autoscaling.describe_auto_scaling_groups(
            AutoScalingGroupNames=[project.asg(tier)])["AutoScalingGroups"][0]
        assert (group["DesiredCapacity"], group["HealthCheckType"]) == (1, "ELB")
        tg = c.elbv2.describe_target_groups(Names=[project.target_group(tier)])["TargetGroups"][0]
        assert tg["HealthCheckPath"] == "/health"

    keys = [o["Key"] for o in c.s3.list_objects_v2(Bucket=out["bucket"])["Contents"]]
    assert sorted(k.split("/")[0] for k in keys) == ["advisor", "data"]
    block = c.s3.get_public_access_block(Bucket=out["bucket"])["PublicAccessBlockConfiguration"]
    assert all(block.values())

    param = c.ssm.get_parameter(Name=project.gemini_param, WithDecryption=True)["Parameter"]
    assert param["Type"] == "SecureString" and param["Value"] == PLACEHOLDER
    assert out["gemini_key_set"] is False

    lb = c.elbv2.describe_load_balancers(Names=[project.alb])["LoadBalancers"][0]
    ports = {l["Port"] for l in c.elbv2.describe_listeners(LoadBalancerArn=lb["LoadBalancerArn"])["Listeners"]}
    assert ports == {80, 8080}


def test_alb_comes_first_and_settings_reach_the_boot_script(env):
    project, c, ami = env
    out = build(project, c, ami)
    advisor, _ = user_data(c, project, "advisor")
    data, _ = user_data(c, project, "data")
    assert f"http://{out['alb_dns_name']}:8080" in advisor
    assert project.table("data") in data and "GEMINI" not in data


def test_app_port_is_open_only_to_the_load_balancer(env):
    project, c, ami = env
    build(project, c, ami)
    groups = {g["GroupName"]: g for g in c.ec2.describe_security_groups()["SecurityGroups"]}
    app, alb = groups[project.app_sg], groups[project.alb_sg]
    rules = [p for p in app["IpPermissions"] if p.get("FromPort") == 3000]
    assert len(rules) == 1 and rules[0]["IpRanges"] == []
    assert rules[0]["UserIdGroupPairs"][0]["GroupId"] == alb["GroupId"]
    assert not any(p.get("FromPort") == 22 for p in app["IpPermissions"])   # SSH_CIDR is empty


def test_second_run_changes_nothing(env):
    project, c, ami = env
    first = build(project, c, ami)
    second = build(project, c, ami)
    assert second["asg_status"] == {"data": "unchanged", "advisor": "unchanged"}
    assert first["alb_dns_name"] == second["alb_dns_name"]
    assert len(c.elbv2.describe_load_balancers()["LoadBalancers"]) == 1
    assert len(c.elbv2.describe_target_groups()["TargetGroups"]) == 2
    assert len(c.autoscaling.describe_auto_scaling_groups()["AutoScalingGroups"]) == 2
    for tier in TIERS:
        assert user_data(c, project, tier)[1] == 1                         # no new template version


def test_a_setting_change_publishes_a_new_version_and_refreshes(env):
    project, c, ami = env
    build(project, c, ami)
    refreshes = []   # moto does not implement start_instance_refresh, so record the call instead
    c.autoscaling.start_instance_refresh = lambda **kwargs: refreshes.append(kwargs) or {"InstanceRefreshId": "x"}
    changed = Project.from_values({**VALUES, "GEMINI_MODEL": "another-model"})
    out = build(changed, c, ami)
    assert user_data(c, changed, "advisor")[1] == 2 and user_data(c, changed, "data")[1] == 1
    assert out["asg_status"]["advisor"] == "refreshing" and out["asg_status"]["data"] == "unchanged"
    assert [r["AutoScalingGroupName"] for r in refreshes] == [changed.asg("advisor")]
    assert refreshes[0]["Preferences"]["MinHealthyPercentage"] == 0   # one instance per tier


def test_scaling_to_two_instances_for_the_demo(env):
    project, c, ami = env
    build(project, c, ami)
    build(Project.from_values({**VALUES, "INSTANCES_PER_TIER": "2"}), c, ami)
    group = c.autoscaling.describe_auto_scaling_groups(AutoScalingGroupNames=[project.asg("advisor")])["AutoScalingGroups"][0]
    assert group["DesiredCapacity"] == 2


def test_stored_key_is_never_overwritten(env):
    project, c, ami = env
    build(project, c, ami)
    c.ssm.put_parameter(Name=project.gemini_param, Type="SecureString", Value="a-real-key-value-0123456789", Overwrite=True)
    out = build(project, c, ami)
    assert c.ssm.get_parameter(Name=project.gemini_param, WithDecryption=True)["Parameter"]["Value"] == "a-real-key-value-0123456789"
    assert out["gemini_key_set"] is True


def test_policies_reach_iam(env):
    project, c, ami = env
    build(project, c, ami)
    doc = c.iam.get_role_policy(RoleName=project.role("advisor"),
                                PolicyName=f"{project.role('advisor')}-policy")["PolicyDocument"]
    text = doc if isinstance(doc, str) else json.dumps(doc)
    assert "ssm:GetParameter" in text and project.gemini_param in text


def test_delete_removes_everything_and_keeps_the_sender(env):
    project, c, ami = env
    build(project, c, ami)
    c.sesv2.create_email_identity(EmailIdentity="recipient@example.com")
    delete_stack(project, c, sleep=lambda _: None)
    delete_stack(project, c, sleep=lambda _: None)            # second run must not fail
    assert c.elbv2.describe_load_balancers()["LoadBalancers"] == []
    assert c.autoscaling.describe_auto_scaling_groups()["AutoScalingGroups"] == []
    assert c.ec2.describe_launch_templates()["LaunchTemplates"] == []
    assert c.dynamodb.list_tables()["TableNames"] == []
    assert not [r for r in c.iam.list_roles()["Roles"] if r["RoleName"].startswith(project.prefix)]
    assert [b for b in c.s3.list_buckets()["Buckets"] if b["Name"].startswith(project.prefix)] == []
    names = {g["GroupName"] for g in c.ec2.describe_security_groups()["SecurityGroups"]}
    assert project.app_sg not in names and project.alb_sg not in names
    identities = [i["IdentityName"] for i in c.sesv2.list_email_identities()["EmailIdentities"]]
    assert identities == [project["SES_SENDER"]]


def test_forget_sender(env):
    project, c, ami = env
    build(project, c, ami)
    delete_stack(project, c, forget_sender=True, sleep=lambda _: None)
    assert c.sesv2.list_email_identities()["EmailIdentities"] == []


def test_dynamo_store_against_the_real_table_shape(env):
    project, c, ami = env
    build(project, c, ami)
    clock = {"t": 1_000_000.0}
    store = DynamoStore(project.table("advisor"), "us-east-2", clock=lambda: clock["t"], client=c.dynamodb)
    store.put("report#x", {"a": 1}, 60)
    assert store.get("report#x") == {"a": 1}
    clock["t"] += 61
    assert store.get("report#x") is None                       # expired even before TTL deletes it
    results = [store.increment("cap#gemini#day", 3, 3600) for _ in range(5)]
    assert results == [True, True, True, False, False]
