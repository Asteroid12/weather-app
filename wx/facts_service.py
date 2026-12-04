"""The weather data tier's job: ZIP + date -> normalized facts, with caching and degradation."""
from __future__ import annotations

import datetime as dt
from concurrent.futures import ThreadPoolExecutor

from .facts import build_facts
from .http import UpstreamError
from .log import log
from .parse import ParseError, parse_nws_grid, parse_open_meteo, parse_points, parse_zip_lookup
from .periods import local_today
from .validate import DATE_PATTERN, ValidationError, validate_date, validate_zip

UTC = dt.timezone.utc
ZIP_API = "https://api.zippopotam.us"
NWS_API = "https://api.weather.gov"
OPEN_METEO_API = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_FIELDS = ("temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,"
                     "wind_gusts_10m,visibility,uv_index,precipitation_probability,precipitation,"
                     "rain,showers,snowfall")


class FactsError(Exception):
    """A request that cannot be answered. Carries the HTTP status and a fixed message."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(code)
        self.status, self.code, self.message = status, code, message


def coarse_date(raw, now: dt.datetime) -> dt.date:
    """Format check and a wide window, before any outside call. The exact window
    (local today at the ZIP through plus 6) is checked once the time zone is known."""
    text = "" if raw is None else str(raw).strip()
    if not DATE_PATTERN.fullmatch(text):
        raise ValidationError("date", "invalid", "Choose a date in the form YYYY-MM-DD.")
    try:
        value = dt.date.fromisoformat(text)
    except ValueError:
        raise ValidationError("date", "invalid", "That date does not exist.")
    today = now.astimezone(UTC).date()
    if value < today - dt.timedelta(days=1):
        raise ValidationError("date", "past", "Choose today or a later date.")
    if value > today + dt.timedelta(days=7):
        raise ValidationError("date", "too_far", "Choose a date within the next 7 days.")
    return value


def open_meteo_url(lat: float, lon: float) -> str:
    return (f"{OPEN_METEO_API}?latitude={lat}&longitude={lon}&hourly={OPEN_METEO_FIELDS}"
            "&timezone=auto&forecast_days=7&wind_speed_unit=mph&temperature_unit=fahrenheit"
            "&precipitation_unit=inch")


class FactsService:
    def __init__(self, fetch, store, user_agent: str, clock=lambda: dt.datetime.now(UTC),
                 fresh_seconds: int = 3600, partial_fresh_seconds: int = 600,
                 stale_seconds: int = 21600, disabled=lambda: frozenset()):
        self.fetch, self.store, self.clock = fetch, store, clock
        self.disabled = disabled
        self.headers = {"User-Agent": user_agent, "Accept": "application/geo+json"}
        self.fresh, self.partial_fresh, self.stale = fresh_seconds, partial_fresh_seconds, stale_seconds

    # ---- cache helpers: a storage failure never blocks a forecast ------------------------
    def _read(self, key: str):
        try:
            return self.store.get(key)
        except Exception as err:  # noqa: BLE001 - any storage error degrades to "no cache"
            log("db_error", stage="read", message=type(err).__name__)
            return None

    def _write(self, key: str, value, ttl: int) -> None:
        try:
            self.store.put(key, value, ttl)
        except Exception as err:  # noqa: BLE001
            log("db_error", stage="write", message=type(err).__name__)

    def _answer(self, entry: dict, cache: str, now: dt.datetime) -> dict:
        return {"facts": entry["facts"], "cache": cache,
                "age_seconds": int(now.timestamp() - entry["fetched_at"])}

    def _stale_or_fail(self, entry, now, stage: str) -> dict:
        if entry:
            log("weather_stale", stage=stage)
            return self._answer(entry, "stale", now)
        log("weather_unavailable", stage=stage)
        raise FactsError(503, "weather_unavailable",
                         "Weather data is unavailable right now. Please try again in a few minutes.")

    def _read_disabled(self) -> frozenset:
        try:
            return frozenset(self.disabled())
        except Exception:  # noqa: BLE001 - a broken switch never breaks a forecast
            return frozenset()

    def _optional(self, stage, url, headers=None, off=frozenset()):
        """A weather source that may fail without failing the request. A source named in the
        chaos switch ('nws' or 'open_meteo') is treated exactly as if it were down."""
        if ("nws" if stage.startswith("nws") else stage) in off:
            log("source_disabled", stage=stage)
            return None
        try:
            return self.fetch(stage, url, headers)
        except UpstreamError as err:
            log("upstream_error", stage=err.stage, status=err.status)
            return None

    # ---- the request ---------------------------------------------------------------------
    def get(self, raw_zip, raw_date) -> dict:
        now = self.clock()
        zip_code = validate_zip(raw_zip)          # refuses non-US codes before any outside call
        date = coarse_date(raw_date, now)
        key = f"facts#{zip_code}#{date.isoformat()}"

        entry = self._read(key)
        if entry:
            age = now.timestamp() - entry["fetched_at"]
            if age <= (self.fresh if entry.get("complete") else self.partial_fresh):
                return self._answer(entry, "hit", now)
            if age > self.stale:
                entry = None

        off = self._read_disabled()
        try:
            found = self.fetch("zip_lookup", f"{ZIP_API}/us/{zip_code}")
        except UpstreamError:
            return self._stale_or_fail(entry, now, "zip_lookup")
        if found is None:
            raise FactsError(404, "zip_not_found", "ZIP code not found.")
        try:
            place = parse_zip_lookup(found)
        except ParseError:
            return self._stale_or_fail(entry, now, "zip_lookup")

        points_doc = self._optional("nws_points",
                                    f"{NWS_API}/points/{place['latitude']},{place['longitude']}",
                                    self.headers, off)
        points = None
        if points_doc is not None:
            try:
                points = parse_points(points_doc)
            except ParseError:
                points = None

        with ThreadPoolExecutor(max_workers=2) as pool:
            grid_job = (pool.submit(self._optional, "nws_grid", points["grid_url"], self.headers, off)
                        if points else None)
            om_job = pool.submit(self._optional, "open_meteo",
                                 open_meteo_url(place["latitude"], place["longitude"]), None, off)
            grid_doc = grid_job.result() if grid_job else None
            om_doc = om_job.result()

        nws = om = None
        try:
            nws = parse_nws_grid(grid_doc) if grid_doc else None
        except ParseError as err:
            log("parse_error", stage="nws_grid", message=str(err))
        try:
            om = parse_open_meteo(om_doc) if om_doc else None
        except ParseError as err:
            log("parse_error", stage="open_meteo", message=str(err))

        tz_name = points["time_zone"] if points else (om_doc or {}).get("timezone")
        if not tz_name or (nws is None and om is None):
            return self._stale_or_fail(entry, now, "weather")

        validate_date(date.isoformat(), local_today(tz_name, now))   # exact window, local date

        facts = build_facts(zip_code, place, date, tz_name, now, nws, om)
        new_entry = {"facts": facts, "fetched_at": now.timestamp(),
                     "complete": nws is not None and om is not None}
        self._write(key, new_entry, self.stale)
        log("weather_success", zip=zip_code, cache="miss",
            sources=facts["sources"])
        return self._answer(new_entry, "miss", now)
