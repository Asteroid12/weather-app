"""Latency SLI for requests that do not wait on outside services.

SLI: client-side response time, measured over SLI_REQUESTS requests per endpoint.
SLO: p95 at or under SLI_TARGET_MS (default 120 ms). New reports depend on NWS, Open-Meteo
and Gemini and are measured separately against the 20 second target.
Run: pytest -m sli -s
"""
import json
import os
import statistics
import time
from pathlib import Path

import pytest
import requests

from tests.integration.conftest import ROOT, fresh_request, post_report

pytestmark = pytest.mark.sli
TARGET_MS = float(os.environ.get("SLI_TARGET_MS", "120"))
REQUESTS = int(os.environ.get("SLI_REQUESTS", "50"))
RESULTS = {}


def measure(call):
    times = []
    for _ in range(REQUESTS):
        started = time.perf_counter()
        response = call()
        times.append((time.perf_counter() - started) * 1000)
        assert response.status_code == 200
    q = statistics.quantiles(times, n=100, method="inclusive")
    return {"p50": statistics.median(times), "p95": q[94], "p99": q[98], "max": max(times), "n": len(times)}


@pytest.fixture(scope="module")
def warm(project, urls):
    zip_code, date = fresh_request(2)
    status, report, _ = post_report(urls["advisor"], zip_code, date, project["SES_SENDER"])
    assert status == 200
    return zip_code, date


@pytest.fixture(scope="module")
def session():
    with requests.Session() as s:   # reuses the connection, as a browser does
        yield s


@pytest.mark.parametrize("name", ["advisor /health", "data /health", "saved report", "cached facts"])
def test_latency_slo(name, urls, project, warm, session):
    zip_code, date = warm
    calls = {
        "advisor /health": lambda: session.get(f"{urls['advisor']}/health", timeout=10),
        "data /health": lambda: session.get(f"{urls['data']}/health", timeout=10),
        "saved report": lambda: session.post(f"{urls['advisor']}/api/report", timeout=10, json={
            "zip": zip_code, "date": date, "gender": "nonbinary", "email": project["SES_SENDER"]}),
        "cached facts": lambda: session.get(f"{urls['data']}/facts", timeout=10,
                                            params={"zip": zip_code, "date": date}),
    }
    stats = measure(calls[name])
    RESULTS[name] = stats
    print(f"\n{name:16} p50 {stats['p50']:6.1f} ms   p95 {stats['p95']:6.1f} ms   "
          f"p99 {stats['p99']:6.1f} ms   max {stats['max']:6.1f} ms   (n={stats['n']}, SLO p95 <= {TARGET_MS:.0f} ms)")
    out = ROOT / "logs" / "sli_results.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"target_ms": TARGET_MS, "results": RESULTS}, indent=2) + "\n")
    assert stats["p95"] <= TARGET_MS
