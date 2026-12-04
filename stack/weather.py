"""The weather advisor stack: roles, launch templates, and the create and delete steps."""
from __future__ import annotations

import base64
import json
import logging
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from botocore.exceptions import ClientError

from . import balancer, compute, network, scaling, storage
from .clients import AwsClients
from .config import Tier, load_dotenv
from .policies import trust_policy
from .util import error_code, ignore_errors
from .weatherconfig import WeatherSettings

log = logging.getLogger("stack")

MAX_USER_DATA_BYTES = 16 * 1024  # the EC2 limit for user-data


class PrerequisiteError(Exception):
    """Something that must exist before the stack can be built."""


# ---- policies (pure functions, easy to test) ----------------------------------------------
def param_arn(region: str, account_id: str, name: str) -> str:
    """ARN of an SSM parameter. The name already starts with a slash."""
    return f"arn:aws:ssm:{region}:{account_id}:parameter{name}"


def secret_read_policy(arn: str) -> dict:
    """May read exactly one parameter, and nothing else."""
    return {
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Action": ["ssm:GetParameter"], "Resource": arn}],
    }


# ---- prerequisites --------------------------------------------------------------------------
def check_prerequisites(aws: AwsClients, settings: WeatherSettings, directory: str | Path = ".") -> str:
    """Stop with a clear message if the Gemini key or the database is missing. Returns DB_HOST."""
    try:
        aws.ssm.get_parameter(Name=settings.gemini_param_name)
    except ClientError as err:
        if error_code(err) != "ParameterNotFound":
            raise
        raise PrerequisiteError(
            f"Parameter {settings.gemini_param_name} was not found. Create it first (Part C).")
    env_file = Path(directory) / "db_outputs.env"
    if not env_file.exists():
        raise PrerequisiteError("db_outputs.env was not found. Run python create_database.py first.")
    return load_dotenv(env_file)["DB_HOST"]


# ---- roles ----------------------------------------------------------------------------------
def ensure_role_with_policy(aws: AwsClients, tier: Tier, policy: dict) -> None:
    """Role, its one inline policy, and an instance profile holding the role."""
    with ignore_errors("EntityAlreadyExists"):
        aws.iam.create_role(
            RoleName=tier.role_name, AssumeRolePolicyDocument=json.dumps(trust_policy()))
    aws.iam.put_role_policy(
        RoleName=tier.role_name, PolicyName=tier.policy_name, PolicyDocument=json.dumps(policy))
    with ignore_errors("EntityAlreadyExists"):
        aws.iam.create_instance_profile(InstanceProfileName=tier.profile_name)
    profile = aws.iam.get_instance_profile(InstanceProfileName=tier.profile_name)
    if tier.role_name not in [r["RoleName"] for r in profile["InstanceProfile"]["Roles"]]:
        aws.iam.add_role_to_instance_profile(
            InstanceProfileName=tier.profile_name, RoleName=tier.role_name)
    log.info("%s role and instance profile are ready.", tier.name)


# ---- user-data (pure functions) -------------------------------------------------------------
def weather_env(settings: WeatherSettings, db_host: str) -> list[str]:
    """Extra service settings for the weather tier. The password is never here."""
    return [
        f'Environment="NWS_USER_AGENT=(itmo-444-544 weather lab, {settings.contact_email})"',
        f"Environment=DB_HOST={db_host}",
        f"Environment=DB_NAME={settings.db_name}",
        f"Environment=DB_USER={settings.db_user}",
        f"Environment=DB_PASSWORD_PARAM={settings.db_password_param}",
        f"Environment=CACHE_SECONDS={settings.cache_seconds}",
    ]


def weather_setup() -> list[str]:
    """The psql client and the RDS certificate bundle, installed at boot."""
    return [
        "dnf install -y postgresql15",
        "curl -sS -o /opt/app/rds-ca.pem https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem",
    ]


def advisor_env(settings: WeatherSettings, alb_dns: str) -> list[str]:
    """Extra service settings for the advisor tier. It needs the ALB address, so the ALB comes first."""
    return [
        f"Environment=WEATHER_URL=http://{alb_dns}:{settings.weather.listener_port}",
        f"Environment=GEMINI_KEY_PARAM={settings.gemini_param_name}",
        f"Environment=GEMINI_MODEL={settings.gemini_model}",
        f"Environment=KEY_CACHE_SECONDS={settings.key_cache_seconds}",
    ]


def build_user_data(settings: WeatherSettings, tier: Tier, extra_env: list[str],
                    extra_setup: list[str] | None = None) -> str:
    """The boot script: write the app files, install Node, run the app as a service."""
    app_js = compute._b64_file(tier.app_dir / "app.js")
    package_json = compute._b64_file(tier.app_dir / "package.json")
    setup = "\n".join(extra_setup or [])
    env = "\n".join(extra_env)
    script = f"""#!/bin/bash
dnf update -y
dnf install -y nodejs
mkdir -p /opt/app
{setup}
echo "{app_js}" | base64 -d > /opt/app/app.js
echo "{package_json}" | base64 -d > /opt/app/package.json
cd /opt/app
npm install --omit=dev
cat > /etc/systemd/system/{tier.name}.service << 'SERVICE'
[Unit]
Description={tier.name} app
After=network.target
[Service]
Environment=PORT={settings.app_port}
Environment=AWS_REGION={settings.region}
{env}
WorkingDirectory=/opt/app
ExecStart=/usr/bin/node /opt/app/app.js
Restart=always
User=ec2-user
[Install]
WantedBy=multi-user.target
SERVICE
chown -R ec2-user:ec2-user /opt/app
systemctl daemon-reload
systemctl enable {tier.name}.service
systemctl start {tier.name}.service
"""
    size = len(script.encode())
    if size > MAX_USER_DATA_BYTES:
        raise network.StackError(
            f"{tier.name} user-data is {size} bytes, over the {MAX_USER_DATA_BYTES} byte EC2 limit.")
    return script


def launch_template_data(settings: WeatherSettings, tier: Tier, user_data: str) -> dict:
    return {
        "ImageId": settings.ami_id,
        "InstanceType": settings.instance_type,
        "KeyName": settings.key_name,
        "SecurityGroupIds": [settings.app_sg_id],
        "IamInstanceProfile": {"Name": tier.profile_name},
        "UserData": base64.b64encode(user_data.encode()).decode(),
        "TagSpecifications": [{
            "ResourceType": "instance",
            "Tags": [{"Key": "Name", "Value": f"{tier.name}-app"}],
        }],
    }


def ensure_launch_template(aws: AwsClients, tier: Tier, data: dict) -> int:
    """Create the template, or publish a new version if it already exists."""
    if not compute.launch_template_exists(aws, tier):
        aws.ec2.create_launch_template(LaunchTemplateName=tier.lt_name, LaunchTemplateData=data)
        log.info("Created launch template %s", tier.lt_name)
        return 1
    response = aws.ec2.create_launch_template_version(
        LaunchTemplateName=tier.lt_name, SourceVersion="1", LaunchTemplateData=data)
    version = response["LaunchTemplateVersion"]["VersionNumber"]
    log.info("Template %s exists, published version %s", tier.lt_name, version)
    return version


# ---- outputs --------------------------------------------------------------------------------
@dataclass
class WeatherOutputs:
    vpc_id: str
    subnet_a: str
    subnet_b: str
    alb_security_group_id: str
    alb_arn: str
    alb_dns_name: str
    weather_tg_arn: str
    advisor_tg_arn: str

    def tg_arn(self, tier_name: str) -> str:
        return {"weather": self.weather_tg_arn, "advisor": self.advisor_tg_arn}[tier_name]

    def save(self, directory: str | Path = ".") -> None:
        directory = Path(directory)
        data = asdict(self)
        (directory / "stack_outputs.json").write_text(json.dumps(data, indent=2) + "\n")
        (directory / "stack_outputs.env").write_text(
            "\n".join(f"{k.upper()}={v}" for k, v in data.items()) + "\n")

    @classmethod
    def load(cls, directory: str | Path = ".") -> "WeatherOutputs":
        return cls(**json.loads((Path(directory) / "stack_outputs.json").read_text()))

    @staticmethod
    def remove(directory: str | Path = ".") -> None:
        for name in ("stack_outputs.json", "stack_outputs.env"):
            (Path(directory) / name).unlink(missing_ok=True)


# ---- create and delete ----------------------------------------------------------------------
def create_weather_stack(settings: WeatherSettings, aws: AwsClients, db_host: str,
                         iam_wait: int = 15, sleep=time.sleep) -> WeatherOutputs:
    """Build everything. The ALB comes before the launch templates. Safe to run twice."""
    account_id = aws.sts.get_caller_identity()["Account"]

    log.info("== 1. IAM roles, one secret each ==")
    ensure_role_with_policy(aws, settings.weather, secret_read_policy(
        param_arn(settings.region, account_id, settings.db_password_param)))
    ensure_role_with_policy(aws, settings.advisor, secret_read_policy(
        param_arn(settings.region, account_id, settings.gemini_param_name)))
    log.info("Waiting %ss for IAM propagation...", iam_wait)
    sleep(iam_wait)

    log.info("== 2. Network and security groups ==")
    vpc_id = network.default_vpc_id(aws)
    subnet_a = network.subnet_in_az(aws, vpc_id, settings.az_a)
    subnet_b = network.subnet_in_az(aws, vpc_id, settings.az_b)
    alb_sg_id = network.ensure_alb_security_group(aws, settings, vpc_id)
    network.restrict_app_security_group(aws, settings, alb_sg_id)

    log.info("== 3. Target groups and the load balancer (the ALB comes first) ==")
    tg_arns = {t.name: balancer.ensure_target_group(aws, settings, t, vpc_id) for t in settings.tiers}
    alb_arn, alb_dns = balancer.ensure_load_balancer(aws, settings, [subnet_a, subnet_b], alb_sg_id)
    for t in settings.tiers:
        balancer.ensure_listener(aws, alb_arn, t.listener_port, tg_arns[t.name])

    log.info("== 4. Launch templates ==")
    weather_ud = build_user_data(
        settings, settings.weather, weather_env(settings, db_host), weather_setup())
    advisor_ud = build_user_data(settings, settings.advisor, advisor_env(settings, alb_dns))
    ensure_launch_template(aws, settings.weather, launch_template_data(settings, settings.weather, weather_ud))
    ensure_launch_template(aws, settings.advisor, launch_template_data(settings, settings.advisor, advisor_ud))

    log.info("== 5. Auto Scaling Groups (these launch the instances) ==")
    for t in settings.tiers:
        scaling.ensure_asg(aws, t, tg_arns[t.name], [subnet_a, subnet_b])

    return WeatherOutputs(
        vpc_id=vpc_id, subnet_a=subnet_a, subnet_b=subnet_b,
        alb_security_group_id=alb_sg_id, alb_arn=alb_arn, alb_dns_name=alb_dns,
        weather_tg_arn=tg_arns["weather"], advisor_tg_arn=tg_arns["advisor"],
    )


def delete_weather_stack(settings: WeatherSettings, aws: AwsClients, sleep=time.sleep) -> None:
    """Delete by name. The Gemini key parameter and the database are left alone."""
    log.info("== Auto Scaling Groups (this also terminates their instances) ==")
    for t in settings.tiers:
        scaling.delete_asg(aws, t.asg_name, sleep=sleep)

    log.info("== Load balancer and target groups ==")
    balancer.delete_load_balancer(aws, settings.alb_name)
    for t in settings.tiers:
        balancer.delete_target_group(aws, t.tg_name)

    log.info("== Security groups ==")
    vpc_id = network.default_vpc_id(aws)
    alb_sg_id = network.find_security_group(aws, settings.alb_sg_name, vpc_id)
    network.restore_app_security_group(aws, settings, alb_sg_id)
    if alb_sg_id:
        network.delete_alb_security_group(aws, alb_sg_id, sleep=sleep)

    log.info("== Launch templates and IAM ==")
    for t in settings.tiers:
        compute.delete_launch_template(aws, t)
        storage.delete_role_and_profile(aws, t)

    WeatherOutputs.remove()
    log.info("Weather stack removed. The Gemini key parameter was left in place.")
