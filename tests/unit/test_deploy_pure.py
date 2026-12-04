import ast
import json
import zipfile
import io
from pathlib import Path

import pytest

from deploy.bootscript import MAX_USER_DATA, build_user_data
from deploy.bundle import build_bundle
from deploy.config import TIERS, Project
from deploy.policies import advisor_policy, data_policy
from stack.config import ConfigError

ROOT = Path(__file__).resolve().parents[2]
ACCOUNT = "123456789012"
VALUES = {
    "AWS_REGION": "us-east-2", "NAME_PREFIX": "t-final", "KEY_NAME": "k", "SSH_CIDR": "",
    "INSTANCE_TYPE": "t3.micro", "AZ_A": "us-east-2a", "AZ_B": "us-east-2b",
    "INSTANCES_PER_TIER": "1", "ADVISOR_LISTENER_PORT": "80", "DATA_LISTENER_PORT": "8080",
    "APP_PORT": "3000", "CONTACT_EMAIL": "c@example.com", "SES_SENDER": "s@example.com",
    "GEMINI_MODEL": "m", "KEY_CACHE_SECONDS": "60", "GEMINI_DAILY_CAP": "150",
    "REPORTS_PER_VISITOR": "60", "EMAILS_PER_VISITOR": "40", "RATE_WINDOW_SECONDS": "600",
    "VERIFY_EVERY_SECONDS": "3600", "REPORT_CACHE_SECONDS": "1800", "FACTS_FRESH_SECONDS": "3600",
    "FACTS_STALE_SECONDS": "21600", "HTTP_TIMEOUT_SECONDS": "4", "HOURLY_COST_USD": "0.07",
}


@pytest.fixture
def project():
    return Project.from_values(VALUES)


def test_missing_keys_are_named():
    with pytest.raises(ConfigError) as err:
        Project.from_values({k: v for k, v in VALUES.items() if k != "SES_SENDER"})
    assert "SES_SENDER" in str(err.value)


def test_real_env_file_loads():
    assert Project.from_file(ROOT / ".env").prefix


def test_names_fit_aws_limits(project):
    for tier in TIERS:
        assert len(project.target_group(tier)) <= 32
    assert len(project.alb) <= 32
    assert len(project.bucket(ACCOUNT)) <= 63


# ---- policies ---------------------------------------------------------------------------
def _statements(policy):
    return policy["Statement"]


@pytest.mark.parametrize("make", [data_policy, advisor_policy])
def test_no_wildcard_actions_or_resources(project, make):
    for s in _statements(make(project, ACCOUNT)):
        actions = s["Action"] if isinstance(s["Action"], list) else [s["Action"]]
        assert all("*" not in a for a in actions)
        assert s["Resource"] != "*"
        assert s["Resource"].count("*") <= 1


def test_data_role_cannot_read_the_gemini_key_or_send_mail(project):
    text = json.dumps(data_policy(project, ACCOUNT))
    assert project.gemini_param not in text and "ses:" not in text and project.table("advisor") not in text
    chaos = [x for x in data_policy(project, ACCOUNT)["Statement"] if x["Sid"] == "ChaosSwitch"][0]
    assert chaos["Resource"] == f"arn:aws:ssm:us-east-2:{ACCOUNT}:parameter{project.chaos_param}"


def test_advisor_reads_exactly_one_parameter(project):
    gemini = [s for s in _statements(advisor_policy(project, ACCOUNT)) if s["Sid"] == "GeminiKey"][0]
    assert gemini["Resource"] == f"arn:aws:ssm:us-east-2:{ACCOUNT}:parameter/t-final/gemini-api-key"


def test_each_tier_reads_only_its_own_code(project):
    assert data_policy(project, ACCOUNT)["Statement"][1]["Resource"].endswith("/data/*")
    assert advisor_policy(project, ACCOUNT)["Statement"][2]["Resource"].endswith("/advisor/*")


# ---- bundle -----------------------------------------------------------------------------
def test_bundle_is_deterministic_and_minimal():
    data1, key1 = build_bundle(ROOT, "data")
    data2, key2 = build_bundle(ROOT, "data")
    assert data1 == data2 and key1 == key2 and key1.startswith("data/app-")
    names = zipfile.ZipFile(io.BytesIO(data1)).namelist()
    assert "tiers/data_app.py" in names and "wx/facts_service.py" in names
    assert "tiers/advisor_app.py" not in names
    assert not any(n.startswith(("tests", "deploy", ".env", "fixtures")) for n in names)


def test_tiers_get_different_bundles():
    assert build_bundle(ROOT, "data")[1] != build_bundle(ROOT, "advisor")[1]


# ---- boot script ------------------------------------------------------------------------
@pytest.fixture
def scripts(project):
    out = {}
    for tier in TIERS:
        env = project.tier_environment(tier, "alb.example.test", ACCOUNT)
        out[tier] = build_user_data(tier, env, project.bucket(ACCOUNT), f"{tier}/app-abc.zip", "us-east-2")
    return out


def test_boot_script_is_python_without_a_shell(scripts):
    for script in scripts.values():
        assert script.startswith("#!/usr/bin/python3\n")
        ast.parse(script)                                   # valid Python
        assert "shell=True" not in script and "bash" not in script and "os.system" not in script


def test_boot_script_size(scripts):
    for script in scripts.values():
        assert len(script.encode()) < MAX_USER_DATA


def test_alb_first_and_settings_present(scripts, project):
    assert "http://alb.example.test:8080" in scripts["advisor"]
    assert project.table("data") in scripts["data"]
    assert "GEMINI" not in scripts["data"] and "SES_SENDER" not in scripts["data"]


def test_boot_script_never_contains_a_secret(scripts):
    for script in scripts.values():
        assert "AIza" not in script and "PASSWORD" not in script.upper().replace("PASSWORD_", "")


def test_unsafe_setting_is_refused():
    with pytest.raises(ValueError):
        build_user_data("data", {"X": "a\nExecStart=/bin/evil"}, "b", "k", "us-east-2")
