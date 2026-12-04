"""Settings for the weather database, read from the same .env file."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import ConfigError, load_dotenv

DB_REQUIRED_KEYS = [
    "AWS_REGION", "AZ_A", "AZ_B", "APP_SECURITY_GROUP_ID",
    "DB_INSTANCE_ID", "DB_NAME", "DB_USER", "DB_SG_NAME",
    "DB_SUBNET_GROUP_NAME", "DB_PASSWORD_PARAM",
]


@dataclass(frozen=True)
class DbSettings:
    region: str
    az_a: str
    az_b: str
    app_sg_id: str
    instance_id: str
    name: str
    user: str
    sg_name: str
    subnet_group_name: str
    password_param: str
    instance_class: str = "db.t4g.micro"
    storage_gb: int = 20
    port: int = 5432

    @classmethod
    def from_values(cls, v: dict) -> "DbSettings":
        missing = [k for k in DB_REQUIRED_KEYS if not v.get(k)]
        if missing:
            raise ConfigError("Missing keys in .env: " + ", ".join(missing))
        return cls(
            region=v["AWS_REGION"], az_a=v["AZ_A"], az_b=v["AZ_B"],
            app_sg_id=v["APP_SECURITY_GROUP_ID"],
            instance_id=v["DB_INSTANCE_ID"], name=v["DB_NAME"], user=v["DB_USER"],
            sg_name=v["DB_SG_NAME"], subnet_group_name=v["DB_SUBNET_GROUP_NAME"],
            password_param=v["DB_PASSWORD_PARAM"],
        )

    @classmethod
    def from_file(cls, path: str | Path = ".env") -> "DbSettings":
        return cls.from_values(load_dotenv(path))
