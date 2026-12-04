"""Settings for the weather advisor stack, read from the same .env file."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import ConfigError, Tier, load_dotenv

WEATHER_REQUIRED_KEYS = [
    "AWS_REGION", "AMI_ID", "KEY_NAME", "INSTANCE_TYPE", "APP_SECURITY_GROUP_ID",
    "AZ_A", "AZ_B", "ALB_NAME", "ALB_SG_NAME",
    "GEMINI_PARAM_NAME", "GEMINI_MODEL", "KEY_CACHE_SECONDS",
    "DB_PASSWORD_PARAM", "DB_NAME", "DB_USER", "CACHE_SECONDS", "CONTACT_EMAIL",
    "WEATHER_ROLE_NAME", "WEATHER_PROFILE_NAME", "WEATHER_LT_NAME", "WEATHER_TG_NAME",
    "WEATHER_ASG_NAME", "WEATHER_LISTENER_PORT",
    "ADVISOR_ROLE_NAME", "ADVISOR_PROFILE_NAME", "ADVISOR_LT_NAME", "ADVISOR_TG_NAME",
    "ADVISOR_ASG_NAME", "ADVISOR_LISTENER_PORT",
]


@dataclass(frozen=True)
class WeatherSettings:
    region: str
    ami_id: str
    key_name: str
    instance_type: str
    app_sg_id: str
    alb_name: str
    alb_sg_name: str
    az_a: str
    az_b: str
    gemini_param_name: str
    gemini_model: str
    key_cache_seconds: int
    db_password_param: str
    db_name: str
    db_user: str
    cache_seconds: int
    contact_email: str
    weather: Tier
    advisor: Tier
    app_port: int = 3000

    @property
    def tiers(self) -> tuple[Tier, Tier]:
        return (self.weather, self.advisor)

    def tier(self, name: str) -> Tier:
        return {"weather": self.weather, "advisor": self.advisor}[name]

    @classmethod
    def from_values(cls, v: dict, base_dir: str | Path = ".") -> "WeatherSettings":
        missing = [k for k in WEATHER_REQUIRED_KEYS if not v.get(k)]
        if missing:
            raise ConfigError("Missing keys in .env: " + ", ".join(missing))
        base = Path(base_dir)

        def tier(prefix: str) -> Tier:
            return Tier(
                name=prefix.lower(),
                role_name=v[f"{prefix}_ROLE_NAME"],
                profile_name=v[f"{prefix}_PROFILE_NAME"],
                lt_name=v[f"{prefix}_LT_NAME"],
                tg_name=v[f"{prefix}_TG_NAME"],
                asg_name=v[f"{prefix}_ASG_NAME"],
                listener_port=int(v[f"{prefix}_LISTENER_PORT"]),
                app_dir=base / f"{prefix.lower()}-app",
            )

        return cls(
            region=v["AWS_REGION"], ami_id=v["AMI_ID"], key_name=v["KEY_NAME"],
            instance_type=v["INSTANCE_TYPE"], app_sg_id=v["APP_SECURITY_GROUP_ID"],
            alb_name=v["ALB_NAME"], alb_sg_name=v["ALB_SG_NAME"],
            az_a=v["AZ_A"], az_b=v["AZ_B"],
            gemini_param_name=v["GEMINI_PARAM_NAME"], gemini_model=v["GEMINI_MODEL"],
            key_cache_seconds=int(v["KEY_CACHE_SECONDS"]),
            db_password_param=v["DB_PASSWORD_PARAM"], db_name=v["DB_NAME"],
            db_user=v["DB_USER"], cache_seconds=int(v["CACHE_SECONDS"]),
            contact_email=v["CONTACT_EMAIL"],
            weather=tier("WEATHER"), advisor=tier("ADVISOR"),
        )

    @classmethod
    def from_file(cls, path: str | Path = ".env") -> "WeatherSettings":
        path = Path(path)
        return cls.from_values(load_dotenv(path), base_dir=path.resolve().parent)
