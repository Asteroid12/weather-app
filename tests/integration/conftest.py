"""Fixtures for tests that run against the deployed stack (integration, sli, chaos)."""
import datetime as dt
import json
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import requests

from deploy.clients import Clients
from deploy.config import Project

ROOT = Path(__file__).resolve().parents[2]
ZIPS = ["30301", "98101", "02108", "33101", "80202", "85004", "97201", "55401",
        "75201", "19103", "64105", "37203", "60616", "94103", "10001"]


@pytest.fixture(scope="session")
def project():
    return Project.from_file(ROOT / ".env")


@pytest.fixture(scope="session")
def clients(project):
    return Clients.create(project.region)


@pytest.fixture(scope="session")
def outputs():
    path = ROOT / "final_outputs.json"
    if not path.exists():
        pytest.skip("final_outputs.json not found. Run python create_stack.py first.")
    return json.loads(path.read_text())


@pytest.fixture(scope="session")
def urls(outputs):
    return {"advisor": outputs["advisor_url"].rstrip("/"), "data": outputs["data_url"].rstrip("/")}


@pytest.fixture(scope="session")
def account(clients):
    return clients.sts.get_caller_identity()["Account"]


def fresh_request(offset: int):
    """A ZIP and date unlikely to be cached yet: they change every minute, per offset."""
    n = int(time.time() // 60) + offset
    day = dt.datetime.now(ZoneInfo("America/Chicago")).date() + dt.timedelta(days=2 + n % 4)
    return ZIPS[n % len(ZIPS)], day.isoformat()


def post_report(base, zip_code, date, email, gender="nonbinary", timeout=45):
    started = time.perf_counter()
    response = requests.post(f"{base}/api/report", timeout=timeout,
                             json={"zip": zip_code, "date": date, "gender": gender, "email": email})
    return response.status_code, response.json(), time.perf_counter() - started
