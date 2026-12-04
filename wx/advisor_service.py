"""The advisor tier's job: validate the form, get facts from the data tier, add advice."""
from __future__ import annotations

import datetime as dt
import time
from dataclasses import dataclass

import requests

from .advice import (AnswerError, build_prompt, check_answer, extract_text, fallback_advice,
                     gemini_request_body, usable_periods)
from .email_service import REPORT_KEY
from .facts_service import coarse_date
from .gemini import GeminiError
from .log import log
from .validate import ValidationError, validate_email, validate_gender, validate_zip

UTC = dt.timezone.utc


@dataclass
class AdvisorSettings:
    model: str = "gemini-3.1-flash-lite"
    daily_cap: int = 150
    reports_per_window: int = 60
    window_seconds: int = 600
    report_cache_seconds: int = 1800
    fallback_cache_seconds: int = 120   # a report without Gemini advice is kept briefly
    email_report_seconds: int = 3600    # long enough to confirm an address and press again


def make_data_client(base_url: str, timeout: float = 30.0, session=None):
    """Return get_facts(zip, date) -> (status, json). Status 0 means no answer."""
    session = session or requests.Session()

    def get_facts(zip_code: str, date: str):
        try:
            response = session.get(f"{base_url}/facts", params={"zip": zip_code, "date": date},
                                   timeout=timeout)
            return response.status_code, response.json()
        except (requests.RequestException, ValueError):
            return 0, None

    return get_facts


def visitor_ip(forwarded_for: str | None, remote_addr: str | None) -> str:
    """The ALB appends the address it saw to X-Forwarded-For, so the last entry is trusted.
    Entries before it come from the client and can be forged."""
    if forwarded_for:
        last = forwarded_for.split(",")[-1].strip()
        if last:
            return last
    return remote_addr or "unknown"


class AdvisorService:
    def __init__(self, get_facts, store, call_gemini, settings: AdvisorSettings | None = None,
                 clock=lambda: dt.datetime.now(UTC)):
        self.get_facts, self.store, self.call_gemini = get_facts, store, call_gemini
        self.settings = settings or AdvisorSettings()
        self.clock = clock

    # ---- validation (before any outside call) ----------------------------------------------
    def validate(self, fields: dict, now: dt.datetime):
        clean, errors = {}, []
        checks = [
            ("zip", lambda: validate_zip(fields.get("zip"))),
            ("date", lambda: coarse_date(fields.get("date"), now).isoformat()),
            ("category", lambda: validate_gender(fields.get("gender"))),
        ]
        checks.append(("email", lambda: validate_email(fields.get("email"))))
        for name, check in checks:
            try:
                clean[name] = check()
            except ValidationError as err:
                errors.append(err)
        return clean, errors

    # ---- storage helpers -----------------------------------------------------------------
    def _allowed(self, key: str, limit: int, ttl: int, fail_open: bool) -> bool:
        try:
            return self.store.increment(key, limit, ttl)
        except Exception as err:  # noqa: BLE001
            log("db_error", stage="increment", key=key.split("#")[0], message=type(err).__name__)
            return fail_open

    def _read(self, key):
        try:
            return self.store.get(key)
        except Exception as err:  # noqa: BLE001
            log("db_error", stage="read", message=type(err).__name__)
            return None

    def _write(self, key, value, ttl):
        try:
            self.store.put(key, value, ttl)
        except Exception as err:  # noqa: BLE001
            log("db_error", stage="write", message=type(err).__name__)

    # ---- advice --------------------------------------------------------------------------
    def advice_for(self, facts: dict, category: str, now: dt.datetime):
        """Returns (advice, source, fallback_reason). Gemini only sees facts and the category."""
        periods = usable_periods(facts)
        if not periods:
            return {}, "none", None
        day = now.astimezone(UTC).date().isoformat()
        if not self._allowed(f"cap#gemini#{day}", self.settings.daily_cap, 2 * 86400, fail_open=False):
            log("gemini_cap_reached", day=day)
            return fallback_advice(facts, category), "fallback", "daily_cap"
        try:
            response = self.call_gemini(gemini_request_body(build_prompt(facts, category)))
            return check_answer(extract_text(response), periods), "gemini", None
        except (GeminiError, AnswerError) as err:
            reason = f"status_{err.status}" if isinstance(err, GeminiError) else str(err)
        except Exception as err:  # noqa: BLE001 - never let advice break the report
            reason = type(err).__name__
        log("gemini_error", reason=reason)
        self._allowed(f"count#gemini_fail#{day}", 10**9, 2 * 86400, fail_open=True)
        return fallback_advice(facts, category), "fallback", "gemini_error"

    # ---- the request ---------------------------------------------------------------------
    def report(self, fields: dict, ip: str):
        """Returns (http_status, body). body is the report, or an error with a fixed message."""
        started = time.monotonic()
        now = self.clock()
        clean, errors = self.validate(fields, now)
        if errors:
            return 400, {"error": "invalid_input",
                         "errors": [{"field": e.field, "message": e.message} for e in errors]}

        key = f"report#{clean['zip']}#{clean['date']}#{clean['category']}"
        saved = self._read(key)
        if saved:
            log("advice_success", zip=clean["zip"], saved=True,
                ms=int((time.monotonic() - started) * 1000))
            return 200, {**saved, "saved": True}

        window = int(now.timestamp()) // self.settings.window_seconds
        if not self._allowed(f"rate#report#{ip}#{window}", self.settings.reports_per_window,
                             self.settings.window_seconds * 2, fail_open=True):
            log("rate_limited", kind="report")
            return 429, {"error": "rate_limited",
                         "message": "Too many new reports from your network. Please wait a few minutes."}

        status, body = self.get_facts(clean["zip"], clean["date"])
        if status == 400 and body:
            return 400, {"error": "invalid_input",
                         "errors": [{"field": body.get("field", "input"), "message": body.get("message", "")}]}
        if status == 404 and body:
            return 404, {"error": body.get("error"), "message": body.get("message", "Not found.")}
        if status != 200 or not body:
            log("weather_call_failed", status=status)
            return 502, {"error": "weather_unavailable",
                         "message": "Weather data is unavailable right now. Please try again in a few minutes."}

        facts = body["facts"]
        advice, source, reason = self.advice_for(facts, clean["category"], now)
        report = {**facts, "advice": advice, "advice_source": source, "fallback_reason": reason,
                  "model": self.settings.model if source == "gemini" else None,
                  "data_cache": body.get("cache"), "data_age_seconds": body.get("age_seconds"),
                  "report_key": key, "created_at": now.isoformat()}
        ttl = (self.settings.fallback_cache_seconds if source == "fallback"
               else self.settings.report_cache_seconds)
        self._write(key, report, ttl)
        self._write(f"keep#{key}", report, self.settings.email_report_seconds)
        log("advice_success", zip=clean["zip"], source=source, data_cache=body.get("cache"),
            ms=int((time.monotonic() - started) * 1000))
        return 200, {**report, "saved": False}

    def saved_report(self, key: str):
        """A report shown earlier, for the 'Back to your report' button. None if gone or invalid."""
        if not REPORT_KEY.fullmatch(key or ""):
            return None
        return self._read(f"keep#{key}") or self._read(key)
