"""Create and delete every AWS resource of the final project. Idempotent in both directions."""
from __future__ import annotations

import base64
import json
import logging
import time
from pathlib import Path

from botocore.exceptions import ClientError

from stack import balancer, network, scaling
from stack.util import error_code, ignore_errors, retry_on

from .bootscript import build_user_data
from .bundle import build_bundle
from .clients import Clients
from .config import TIERS, Project
from .policies import policy_for, trust_policy

log = logging.getLogger("deploy")

AMI_PARAM = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
PLACEHOLDER = "not-set-yet"
HEALTH_CHECK = {
    "HealthCheckProtocol": "HTTP", "HealthCheckPath": "/health",
    "HealthCheckIntervalSeconds": 10, "HealthCheckTimeoutSeconds": 5,
    "HealthyThresholdCount": 2, "UnhealthyThresholdCount": 2, "Matcher": {"HttpCode": "200"},
}


def _tags(project: Project) -> list[dict]:
    return [{"Key": "Project", "Value": project.prefix}]
# ---- 1. tables ------------------------------------------------------------------------------
def ensure_table(c: Clients, project: Project, tier: str) -> None:
    """On-demand, key pk, TTL on expiresAt. Point-in-time recovery stays off (no backups)."""
    name = project.table(tier)
    try:
        c.dynamodb.describe_table(TableName=name)
        log.info("Table %s already exists, skipping.", name)
    except ClientError as err:
        if error_code(err) != "ResourceNotFoundException":
            raise
        c.dynamodb.create_table(
            TableName=name, BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}], Tags=_tags(project))
        c.dynamodb.get_waiter("table_exists").wait(TableName=name)
        log.info("Created table %s", name)
    ttl = c.dynamodb.describe_time_to_live(TableName=name)["TimeToLiveDescription"]
    if ttl.get("TimeToLiveStatus") not in ("ENABLED", "ENABLING"):
        c.dynamodb.update_time_to_live(
            TableName=name, TimeToLiveSpecification={"Enabled": True, "AttributeName": "expiresAt"})


def delete_table(c: Clients, project: Project, tier: str) -> bool:
    """Request the deletion without waiting. True if a deletion was started."""
    with ignore_errors("ResourceNotFoundException"):
        c.dynamodb.delete_table(TableName=project.table(tier))
        log.info("Deleting table %s", project.table(tier))
        return True
    return False


# ---- 2. bucket and code -----------------------------------------------------------------------
def ensure_bucket(c: Clients, project: Project, account: str) -> str:
    name = project.bucket(account)
    try:
        c.s3.head_bucket(Bucket=name)
    except ClientError as err:
        if error_code(err) not in ("404", "NoSuchBucket", "NotFound"):
            raise   # 403: someone else owns the name
        args = {"Bucket": name}
        if project.region != "us-east-1":
            args["CreateBucketConfiguration"] = {"LocationConstraint": project.region}
        c.s3.create_bucket(**args)
        log.info("Created bucket %s", name)
    c.s3.put_public_access_block(Bucket=name, PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True,
        "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
    return name


def upload_bundles(c: Clients, bucket: str, root: Path) -> dict:
    """Upload each tier's code under its content hash. Unchanged code is not uploaded again."""
    keys = {}
    for tier in TIERS:
        data, key = build_bundle(root, tier)
        try:
            c.s3.head_object(Bucket=bucket, Key=key)
        except ClientError as err:
            if error_code(err) not in ("404", "NoSuchKey", "NotFound"):
                raise
            c.s3.put_object(Bucket=bucket, Key=key, Body=data, ServerSideEncryption="AES256")
            log.info("Uploaded %s", key)
        keys[tier] = key
    return keys


def delete_bucket(c: Clients, project: Project, account: str) -> None:
    name = project.bucket(account)
    with ignore_errors("NoSuchBucket"):
        for page in c.s3.get_paginator("list_objects_v2").paginate(Bucket=name):
            objects = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if objects:
                c.s3.delete_objects(Bucket=name, Delete={"Objects": objects})
        c.s3.delete_bucket(Bucket=name)
        log.info("Deleted bucket %s", name)
# ---- 3. Gemini key slot --------------------------------------------------------------------------
def ensure_gemini_param(c: Clients, project: Project) -> None:
    """Create the encrypted slot with a placeholder. Never overwrite a stored key."""
    try:
        c.ssm.get_parameter(Name=project.gemini_param)
    except ClientError as err:
        if error_code(err) != "ParameterNotFound":
            raise
        c.ssm.put_parameter(Name=project.gemini_param, Type="SecureString", Value=PLACEHOLDER,
                            Tags=_tags(project))
        log.info("Created parameter %s (placeholder)", project.gemini_param)


def gemini_key_is_set(c: Clients, project: Project) -> bool:
    """True once the real key is stored. The value is compared, never printed."""
    try:
        value = c.ssm.get_parameter(Name=project.gemini_param, WithDecryption=True)["Parameter"]["Value"]
    except ClientError:
        return False
    return value != PLACEHOLDER


def delete_gemini_param(c: Clients, project: Project) -> None:
    with ignore_errors("ParameterNotFound"):
        c.ssm.delete_parameter(Name=project.gemini_param)
# ---- 4. SES ---------------------------------------------------------------------------------------
def ensure_sender(c: Clients, project: Project) -> str:
    """'verified' or 'pending'. A new sender gets a confirmation email that you click once."""
    sender = project["SES_SENDER"]
    try:
        identity = c.sesv2.get_email_identity(EmailIdentity=sender)
    except ClientError as err:
        if error_code(err) != "NotFoundException":
            raise
        c.sesv2.create_email_identity(EmailIdentity=sender)
        log.info("Created SES sender identity; check that inbox for the confirmation link.")
        return "pending"
    return "verified" if identity.get("VerifiedForSendingStatus") else "pending"


def delete_email_identities(c: Clients, project: Project, forget_sender: bool = False) -> int:
    """Remove recipient addresses (privacy), and the sender too if asked. Returns the count."""
    sender, removed, token = project["SES_SENDER"], 0, None
    while True:
        page = c.sesv2.list_email_identities(**({"NextToken": token} if token else {}))
        for item in page.get("EmailIdentities", []):
            if item.get("IdentityType") != "EMAIL_ADDRESS":
                continue
            if item["IdentityName"] == sender and not forget_sender:
                continue
            with ignore_errors("NotFoundException"):
                c.sesv2.delete_email_identity(EmailIdentity=item["IdentityName"])
                removed += 1
        token = page.get("NextToken")
        if not token:
            return removed
# ---- 5. IAM ---------------------------------------------------------------------------------------
def ensure_role(c: Clients, project: Project, tier: str, account: str) -> None:
    role, profile = project.role(tier), project.profile(tier)
    with ignore_errors("EntityAlreadyExists"):
        c.iam.create_role(RoleName=role, AssumeRolePolicyDocument=json.dumps(trust_policy()),
                          Tags=_tags(project))
    c.iam.put_role_policy(RoleName=role, PolicyName=f"{role}-policy",
                          PolicyDocument=json.dumps(policy_for(tier, project, account)))
    with ignore_errors("EntityAlreadyExists"):
        c.iam.create_instance_profile(InstanceProfileName=profile)
    roles = [r["RoleName"] for r in c.iam.get_instance_profile(InstanceProfileName=profile)["InstanceProfile"]["Roles"]]
    if role not in roles:
        c.iam.add_role_to_instance_profile(InstanceProfileName=profile, RoleName=role)


def delete_role(c: Clients, project: Project, tier: str) -> None:
    role, profile = project.role(tier), project.profile(tier)
    with ignore_errors("NoSuchEntity"):
        c.iam.remove_role_from_instance_profile(InstanceProfileName=profile, RoleName=role)
    with ignore_errors("NoSuchEntity"):
        c.iam.delete_instance_profile(InstanceProfileName=profile)
    with ignore_errors("NoSuchEntity"):
        c.iam.delete_role_policy(RoleName=role, PolicyName=f"{role}-policy")
    with ignore_errors("NoSuchEntity"):
        c.iam.delete_role(RoleName=role)

# ---- 6. security groups ------------------------------------------------------------------------
def _ensure_group(c, project, name, description, vpc_id) -> str:
    group_id = network.find_security_group(c, name, vpc_id)
    if group_id is None:
        group_id = c.ec2.create_security_group(
            GroupName=name, Description=description, VpcId=vpc_id,
            TagSpecifications=[{"ResourceType": "security-group", "Tags": _tags(project)}])["GroupId"]
        log.info("Created security group %s", name)
    return group_id


def _allow(c, group_id, permission) -> None:
    with ignore_errors("InvalidPermission.Duplicate"):
        c.ec2.authorize_security_group_ingress(GroupId=group_id, IpPermissions=[permission])


def ensure_security_groups(c: Clients, project: Project, vpc_id: str) -> tuple[str, str]:
    alb = _ensure_group(c, project, project.alb_sg, "Load balancer: open on the two listener ports", vpc_id)
    app = _ensure_group(c, project, project.app_sg, "App instances: app port from the load balancer only", vpc_id)
    for tier in TIERS:
        port = project.listener_port(tier)
        _allow(c, alb, {"IpProtocol": "tcp", "FromPort": port, "ToPort": port,
                        "IpRanges": [{"CidrIp": "0.0.0.0/0"}]})
    port = project.int("APP_PORT")
    _allow(c, app, {"IpProtocol": "tcp", "FromPort": port, "ToPort": port,
                    "UserIdGroupPairs": [{"GroupId": alb}]})
    if project.ssh_cidr:
        _allow(c, app, {"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22,
                        "IpRanges": [{"CidrIp": project.ssh_cidr}]})
    return alb, app


def delete_security_groups(c: Clients, project: Project, sleep=time.sleep) -> None:
    vpc_id = network.default_vpc_id(c)
    for name in (project.app_sg, project.alb_sg):   # the app group refers to the ALB group, so it goes first
        group_id = network.find_security_group(c, name, vpc_id)
        if group_id:
            with ignore_errors("InvalidGroup.NotFound"):
                retry_on({"DependencyViolation"}, lambda g=group_id: c.ec2.delete_security_group(GroupId=g),
                         attempts=12, delay=15, sleep=sleep)
                log.info("Deleted security group %s", name)
# ---- 7. load balancer -----------------------------------------------------------------------------
def ensure_target_group(c: Clients, project: Project, tier: str, vpc_id: str) -> str:
    arn = balancer.find_target_group(c, project.target_group(tier))
    if not arn:
        arn = c.elbv2.create_target_group(
            Name=project.target_group(tier), Protocol="HTTP", Port=project.int("APP_PORT"),
            VpcId=vpc_id, TargetType="instance", Tags=_tags(project), **HEALTH_CHECK,
        )["TargetGroups"][0]["TargetGroupArn"]
    # The default is 300 s of draining before an instance is let go. Requests here take seconds,
    # so 30 s is plenty, and replacements and deletes no longer wait five minutes per instance.
    c.elbv2.modify_target_group_attributes(TargetGroupArn=arn, Attributes=[
        {"Key": "deregistration_delay.timeout_seconds", "Value": "30"}])
    return arn


def ensure_load_balancer(c: Clients, project: Project, subnets: list[str], sg: str) -> tuple[str, str]:
    lb = balancer.find_load_balancer(c, project.alb)
    if lb:
        return lb["LoadBalancerArn"], lb["DNSName"]
    lb = c.elbv2.create_load_balancer(
        Name=project.alb, Subnets=subnets, SecurityGroups=[sg], Scheme="internet-facing",
        Type="application", Tags=_tags(project))["LoadBalancers"][0]
    log.info("Waiting for the load balancer to become active...")
    c.elbv2.get_waiter("load_balancer_available").wait(LoadBalancerArns=[lb["LoadBalancerArn"]])
    return lb["LoadBalancerArn"], lb["DNSName"]
# ---- 8. launch templates ----------------------------------------------------------------------------
def latest_ami(c: Clients) -> str:
    return c.ssm.get_parameter(Name=AMI_PARAM)["Parameter"]["Value"]


def launch_template_data(project: Project, tier: str, ami: str, app_sg: str, user_data: str) -> dict:
    return {
        "ImageId": ami,
        "InstanceType": project["INSTANCE_TYPE"],
        "KeyName": project["KEY_NAME"],
        "SecurityGroupIds": [app_sg],
        "IamInstanceProfile": {"Name": project.profile(tier)},
        "UserData": base64.b64encode(user_data.encode()).decode(),
        "MetadataOptions": {"HttpTokens": "required"},     # IMDSv2 only
        "TagSpecifications": [{"ResourceType": "instance", "Tags": [
            {"Key": "Name", "Value": f"{tier}-app"}, *_tags(project)]}],
    }


COMPARED = ("ImageId", "InstanceType", "KeyName", "UserData")


def ensure_launch_template(c: Clients, project: Project, tier: str, data: dict) -> tuple[int, bool]:
    """Returns (version, changed). A new version is published only when something changed."""
    name = project.launch_template(tier)
    try:
        c.ec2.describe_launch_templates(LaunchTemplateNames=[name])
    except ClientError as err:
        if error_code(err) != "InvalidLaunchTemplateName.NotFoundException":
            raise
        c.ec2.create_launch_template(LaunchTemplateName=name, LaunchTemplateData=data, TagSpecifications=[
            {"ResourceType": "launch-template", "Tags": _tags(project)}])
        log.info("Created launch template %s", name)
        return 1, True
    versions = c.ec2.describe_launch_template_versions(LaunchTemplateName=name)["LaunchTemplateVersions"]
    latest = max(versions, key=lambda v: v["VersionNumber"])
    if all(latest["LaunchTemplateData"].get(k) == data[k] for k in COMPARED):
        log.info("Launch template %s unchanged (version %s).", name, latest["VersionNumber"])
        return latest["VersionNumber"], False
    version = c.ec2.create_launch_template_version(
        LaunchTemplateName=name, LaunchTemplateData=data)["LaunchTemplateVersion"]["VersionNumber"]
    c.ec2.modify_launch_template(LaunchTemplateName=name, DefaultVersion=str(version))
    log.info("Launch template %s: published version %s", name, version)
    return version, True


def delete_launch_template(c: Clients, project: Project, tier: str) -> None:
    """Look before deleting, so a template that is already gone is not an error."""
    name = project.launch_template(tier)
    try:
        c.ec2.describe_launch_templates(LaunchTemplateNames=[name])
    except ClientError as err:
        if error_code(err) == "InvalidLaunchTemplateName.NotFoundException":
            return
        raise
    with ignore_errors("InvalidLaunchTemplateName.NotFoundException", "InvalidLaunchTemplateId.NotFound"):
        c.ec2.delete_launch_template(LaunchTemplateName=name)
        log.info("Deleted launch template %s", name)
# ---- 9. auto scaling --------------------------------------------------------------------------------
def ensure_asg(c: Clients, project: Project, tier: str, tg_arn: str, subnets: list[str],
               template_changed: bool) -> str:
    name, count = project.asg(tier), project.int("INSTANCES_PER_TIER")
    existing = scaling.find_asg(c, name)
    if not existing:
        c.autoscaling.create_auto_scaling_group(
            AutoScalingGroupName=name,
            LaunchTemplate={"LaunchTemplateName": project.launch_template(tier), "Version": "$Latest"},
            MinSize=count, MaxSize=2, DesiredCapacity=count,
            VPCZoneIdentifier=",".join(subnets), TargetGroupARNs=[tg_arn],
            HealthCheckType="ELB", HealthCheckGracePeriod=300,
            Tags=[{"ResourceId": name, "ResourceType": "auto-scaling-group", "Key": k, "Value": v,
                   "PropagateAtLaunch": True}
                  for k, v in (("Name", f"{tier}-app"), ("Project", project.prefix))])
        log.info("Created Auto Scaling Group %s with %s instance(s)", name, count)
        return "created"
    if existing["DesiredCapacity"] != count or existing["MinSize"] != count:
        c.autoscaling.update_auto_scaling_group(AutoScalingGroupName=name, MinSize=count,
                                                MaxSize=2, DesiredCapacity=count)
        log.info("Auto Scaling Group %s now has %s instance(s)", name, count)
    if template_changed:
        try:
            c.autoscaling.start_instance_refresh(
                AutoScalingGroupName=name,
                Preferences={"MinHealthyPercentage": 50 if count == 2 else 0, "InstanceWarmup": 300})
            log.info("Started an instance refresh for %s", name)
            return "refreshing"
        except ClientError as err:
            if error_code(err) != "InstanceRefreshInProgress":
                raise
            log.info("An instance refresh is already running for %s", name)
    return "unchanged"

# ---- the whole stack -------------------------------------------------------------------------------------
def create_stack(project: Project, c: Clients, root: Path, ami: str | None = None,
                 iam_wait: int = 15, sleep=time.sleep) -> dict:
    account = c.sts.get_caller_identity()["Account"]

    log.info("== 1. Tables ==")
    for tier in TIERS:
        ensure_table(c, project, tier)

    log.info("== 2. Code bucket ==")
    bucket = ensure_bucket(c, project, account)
    keys = upload_bundles(c, bucket, Path(root))

    log.info("== 3. Gemini key slot and SES sender ==")
    ensure_gemini_param(c, project)
    sender = ensure_sender(c, project)

    log.info("== 4. Roles ==")
    for tier in TIERS:
        ensure_role(c, project, tier, account)
    log.info("Waiting %ss for IAM to propagate...", iam_wait)
    sleep(iam_wait)

    log.info("== 5. Network and load balancer (before the launch templates) ==")
    vpc_id = network.default_vpc_id(c)
    subnets = [network.subnet_in_az(c, vpc_id, project[az]) for az in ("AZ_A", "AZ_B")]
    alb_sg, app_sg = ensure_security_groups(c, project, vpc_id)
    target_groups = {tier: ensure_target_group(c, project, tier, vpc_id) for tier in TIERS}
    alb_arn, dns = ensure_load_balancer(c, project, subnets, alb_sg)
    for tier in TIERS:
        balancer.ensure_listener(c, alb_arn, project.listener_port(tier), target_groups[tier])

    log.info("== 6. Launch templates and Auto Scaling Groups ==")
    ami = ami or latest_ami(c)
    status = {}
    for tier in TIERS:
        env = project.tier_environment(tier, dns, account)
        user_data = build_user_data(tier, env, bucket, keys[tier], project.region)
        _, changed = ensure_launch_template(c, project, tier,
                                            launch_template_data(project, tier, ami, app_sg, user_data))
        status[tier] = ensure_asg(c, project, tier, target_groups[tier], subnets, changed)

    advisor_port = project.listener_port("advisor")
    return {
        "alb_dns_name": dns,
        "advisor_url": f"http://{dns}" + ("" if advisor_port == 80 else f":{advisor_port}") + "/",
        "data_url": f"http://{dns}:{project.listener_port('data')}/",
        "target_groups": target_groups,
        "bucket": bucket,
        "sender_status": sender,
        "gemini_key_set": gemini_key_is_set(c, project),
        "asg_status": status,
    }


def _request_asg_deletions(c: Clients, project: Project) -> None:
    for tier in TIERS:
        if scaling.find_asg(c, project.asg(tier)):
            c.autoscaling.delete_auto_scaling_group(AutoScalingGroupName=project.asg(tier), ForceDelete=True)
            log.info("Deleting Auto Scaling Group %s (and its instances)", project.asg(tier))


def _wait_for_compute(c: Clients, project: Project, timeout: int = 900, poll: int = 10,
                      sleep=time.sleep) -> None:
    """Wait for both Auto Scaling Groups and the load balancer together, not one after another."""
    waited = 0
    while True:
        left = [project.asg(t) for t in TIERS if scaling.find_asg(c, project.asg(t))]
        if balancer.find_load_balancer(c, project.alb):
            left.append(project.alb)
        if not left:
            log.info("Instances and load balancer are gone after %ss.", waited)
            return
        if waited >= timeout:
            log.warning("Still deleting after %ss: %s. Check the console.", waited, ", ".join(left))
            return
        if waited % 30 == 0:
            log.info("Waiting for: %s", ", ".join(left))
        sleep(poll)
        waited += poll


def delete_stack(project: Project, c: Clients, forget_sender: bool = False, sleep=time.sleep) -> None:
    """Start everything that does not depend on anything else, then wait once, then finish."""
    account = c.sts.get_caller_identity()["Account"]

    log.info("== 1. Start every independent deletion ==")
    _request_asg_deletions(c, project)
    lb = balancer.find_load_balancer(c, project.alb)
    if lb:
        c.elbv2.delete_load_balancer(LoadBalancerArn=lb["LoadBalancerArn"])
        log.info("Deleting load balancer %s", project.alb)
    tables = [tier for tier in TIERS if delete_table(c, project, tier)]
    delete_bucket(c, project, account)
    delete_gemini_param(c, project)
    with ignore_errors("ParameterNotFound"):
        c.ssm.delete_parameter(Name=project.chaos_param)   # in case a chaos test was interrupted
    removed = delete_email_identities(c, project, forget_sender)
    log.info("Removed %s email address(es) from SES%s.", removed,
             "" if forget_sender else " (sender kept; use --forget-sender to remove it)")

    log.info("== 2. Wait for the instances and the load balancer ==")
    _wait_for_compute(c, project, sleep=sleep)

    log.info("== 3. Target groups, security groups, launch templates, roles ==")
    for tier in TIERS:
        balancer.delete_target_group(c, project.target_group(tier))
    delete_security_groups(c, project, sleep=sleep)
    for tier in TIERS:
        delete_launch_template(c, project, tier)
        delete_role(c, project, tier)
    for tier in tables:
        c.dynamodb.get_waiter("table_not_exists").wait(TableName=project.table(tier))
    log.info("Cleanup complete.")
