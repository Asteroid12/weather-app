"""Weather data tier: GET /facts?zip=NNNNN&date=YYYY-MM-DD returns normalized facts as JSON.

It never sees the user's email or gender, and never calls Gemini.
"""
from __future__ import annotations

import os

from flask import Flask, jsonify, request

from wx.facts_service import FactsError, FactsService
from wx.http import make_fetcher
from wx.store import DynamoStore, MemoryStore
from wx.validate import ValidationError


def create_app(service: FactsService) -> Flask:
    app = Flask(__name__)

    @app.get("/health")
    def health():
        return jsonify(service="weather-data", ok=True)

    @app.get("/facts")
    def facts():
        try:
            return jsonify(service.get(request.args.get("zip"), request.args.get("date")))
        except ValidationError as err:
            return jsonify(error="invalid_input", field=err.field, code=err.code,
                           message=err.message), 400
        except FactsError as err:
            return jsonify(error=err.code, message=err.message), err.status

    return app


def chaos_reader(param: str | None, region: str, cache_seconds: int = 30, ssm=None, clock=None):
    """Which sources a chaos test has switched off. A missing parameter means none."""
    import time
    clock = clock or time.time
    state = {"value": frozenset(), "at": float("-inf")}

    def read() -> frozenset:
        if not param:
            return frozenset()
        if clock() - state["at"] < cache_seconds:
            return state["value"]
        nonlocal ssm
        try:
            if ssm is None:
                import boto3
                ssm = boto3.client("ssm", region_name=region)
            raw = ssm.get_parameter(Name=param)["Parameter"]["Value"]
            value = frozenset(x.strip() for x in raw.split(",") if x.strip())
        except Exception:  # noqa: BLE001 - not found, or no permission: nothing is switched off
            value = frozenset()
        state.update(value=value, at=clock())
        return value

    return read


def service_from_env() -> FactsService:
    """Settings come from the environment, which the boot script fills from .env."""
    table = os.environ.get("FACTS_TABLE")
    store = (DynamoStore(table, os.environ["AWS_REGION"]) if table else MemoryStore())
    contact = os.environ.get("CONTACT_EMAIL", "student@example.com")
    return FactsService(
        fetch=make_fetcher(timeout=float(os.environ.get("HTTP_TIMEOUT_SECONDS", "4"))),
        store=store,
        disabled=chaos_reader(os.environ.get("CHAOS_PARAM"), os.environ.get("AWS_REGION", "us-east-2")),
        user_agent=f"(itmo-544 weather advisor, {contact})",
        fresh_seconds=int(os.environ.get("FACTS_FRESH_SECONDS", "3600")),
        stale_seconds=int(os.environ.get("FACTS_STALE_SECONDS", "21600")),
    )


if __name__ == "__main__":
    from waitress import serve
    serve(create_app(service_from_env()), host="0.0.0.0", port=int(os.environ.get("PORT", "3000")))
