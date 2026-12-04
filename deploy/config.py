"""Deployment settings from .env, and every resource name derived from NAME_PREFIX."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from stack.config import ConfigError, load_dotenv

TIERS = ("data", "advisor")
TIER_MODULES = {"data": "tiers.data_app", "advisor": "tiers.advisor_app"}

REQUIRED = [
    "AWS_REGION", "NAME_PREFIX", "KEY_NAME", "INSTANCE_TYPE", "AZ_A", "AZ_B",
    "INSTANCES_PER_TIER", "ADVISOR_LISTENER_PORT", "DATA_LISTENER_PORT", "APP_PORT",
    "CONTACT_EMAIL", "SES_SENDER", "GEMINI_MODEL", "KEY_CACHE_SECONDS", "GEMINI_DAILY_CAP",
    "REPORTS_PER_VISITOR", "EMAILS_PER_VISITOR", "RATE_WINDOW_SECONDS", "VERIFY_EVERY_SECONDS",
    "REPORT_CACHE_SECONDS", "FACTS_FRESH_SECONDS", "FACTS_STALE_SECONDS", "HTTP_TIMEOUT_SECONDS",
    "HOURLY_COST_USD",
]


@dataclass(frozen=True)
class Project:
    values: dict

    @classmethod
    def from_values(cls, values: dict) -> "Project":
        missing = [k for k in REQUIRED if not values.get(k)]
        if missing:
            raise ConfigError("Missing keys in .env: " + ", ".join(missing))
        if int(values["INSTANCES_PER_TIER"]) not in (1, 2):
            raise ConfigError("INSTANCES_PER_TIER must be 1 or 2")
        return cls(dict(values))

    @classmethod
    def from_file(cls, path: str | Path = ".env") -> "Project":
        return cls.from_values(load_dotenv(path))

    def __getitem__(self, key: str) -> str:
        return self.values[key]

    def int(self, key: str) -> int:
        return int(self.values[key])

    # ---- names ------------------------------------------------------------------------
    @property
    def prefix(self) -> str:
        return self.values["NAME_PREFIX"]

    @property
    def region(self) -> str:
        return self.values["AWS_REGION"]

    @property
    def ssh_cidr(self) -> str:
        return self.values.get("SSH_CIDR", "")

    def table(self, tier: str) -> str:
        return f"{self.prefix}-{'facts' if tier == 'data' else 'advisor'}"

    def role(self, tier: str) -> str:
        return f"{self.prefix}-{tier}-role"

    def profile(self, tier: str) -> str:
        return f"{self.prefix}-{tier}-profile"

    def launch_template(self, tier: str) -> str:
        return f"{self.prefix}-{tier}-lt"

    def target_group(self, tier: str) -> str:
        return f"{self.prefix}-{tier}-tg"

    def asg(self, tier: str) -> str:
        return f"{self.prefix}-{tier}-asg"

    def listener_port(self, tier: str) -> int:
        return self.int("DATA_LISTENER_PORT" if tier == "data" else "ADVISOR_LISTENER_PORT")

    def bucket(self, account_id: str) -> str:
        return f"{self.prefix}-app-{account_id}"

    @property
    def gemini_param(self) -> str:
        return f"/{self.prefix}/gemini-api-key"

    @property
    def chaos_param(self) -> str:
        return f"/{self.prefix}/chaos/disabled-sources"

    @property
    def alb(self) -> str:
        return f"{self.prefix}-alb"

    @property
    def alb_sg(self) -> str:
        return f"{self.prefix}-alb-sg"

    @property
    def app_sg(self) -> str:
        return f"{self.prefix}-app-sg"

    # ---- what each tier is told at boot (never a secret) ----------------------------------
    def tier_environment(self, tier: str, alb_dns: str, account_id: str) -> dict:
        common = {"AWS_REGION": self.region, "PORT": self["APP_PORT"],
                  "RATE_WINDOW_SECONDS": self["RATE_WINDOW_SECONDS"]}
        if tier == "data":
            return {**common,
                    "FACTS_TABLE": self.table("data"),
                    "CHAOS_PARAM": self.chaos_param,
                    "CONTACT_EMAIL": self["CONTACT_EMAIL"],
                    "HTTP_TIMEOUT_SECONDS": self["HTTP_TIMEOUT_SECONDS"],
                    "FACTS_FRESH_SECONDS": self["FACTS_FRESH_SECONDS"],
                    "FACTS_STALE_SECONDS": self["FACTS_STALE_SECONDS"]}
        return {**common,
                "ADVISOR_TABLE": self.table("advisor"),
                "DATA_URL": f"http://{alb_dns}:{self.listener_port('data')}",
                "GEMINI_KEY_PARAM": self.gemini_param,
                "GEMINI_MODEL": self["GEMINI_MODEL"],
                "KEY_CACHE_SECONDS": self["KEY_CACHE_SECONDS"],
                "GEMINI_DAILY_CAP": self["GEMINI_DAILY_CAP"],
                "REPORTS_PER_VISITOR": self["REPORTS_PER_VISITOR"],
                "EMAILS_PER_VISITOR": self["EMAILS_PER_VISITOR"],
                "VERIFY_EVERY_SECONDS": self["VERIFY_EVERY_SECONDS"],
                "REPORT_CACHE_SECONDS": self["REPORT_CACHE_SECONDS"],
                "FALLBACK_CACHE_SECONDS": self.values.get("FALLBACK_CACHE_SECONDS", "120"),
                "SES_SENDER": self["SES_SENDER"]}
