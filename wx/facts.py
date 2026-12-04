"""Turn parsed weather series into the seven measured or derived items for each period.

Advice items (road conditions, dressing, accessories) are added later by the advisor tier.
Every item is either {"status": "ok", "source": ..., values...} or
{"status": "not_available", "reason": ...}. A missing value is never shown as zero.
"""
from __future__ import annotations

import datetime as dt
from statistics import mean

from .periods import period_hours, remaining_hours, to_utc

NWS = "NWS"
OPEN_METEO = "Open-Meteo"

# Which sources may supply each field, in order of preference (see docs/source_map.md).
SOURCE_ORDER = {
    "temperature_f": (NWS, OPEN_METEO),
    "feels_like_f": (NWS, OPEN_METEO),
    "wind_mph": (NWS, OPEN_METEO),
    "gust_mph": (NWS, OPEN_METEO),
    "humidity_pct": (NWS, OPEN_METEO),
    "precip_chance_pct": (NWS, OPEN_METEO),
    "visibility_mi": (OPEN_METEO,),   # NWS returns no visibility values
    "uv_index": (OPEN_METEO,),        # NWS has no UV field
    "rain_in": (OPEN_METEO,),         # one method for all 7 days, separated from snow
    "snow_in": (OPEN_METEO,),
}

# Thresholds from docs/report_definition.md
RAIN_HEAVY_IN_PER_H = 0.30     # heavy is above this hourly rate
RAIN_MIN_IN_PER_H = 0.01       # below this an hour is dry
CHANCE_THRESHOLD_PCT = 30      # NWS "chance" wording starts at 30 %
SNOW_HEAVY_IN_PER_H = 1.0
SNOW_HEAVY_TOTAL_IN = 3.0
SNOW_MIN_TOTAL_IN = 0.1
SNOW_MAX_TEMP_F = 34           # a chance of precipitation counts as possible snow only at or below this
VISIBILITY_POOR_MI = 1.0
VISIBILITY_REDUCED_MI = 3.0

ATTRIBUTION = [
    "Forecast data from the National Weather Service (weather.gov)",
    "Weather data by Open-Meteo.com (CC BY 4.0)",
    "ZIP code locations from Zippopotam.us",
]


# ---- categories (pure, tested on their boundaries) ---------------------------------------
def rain_category(max_hourly_in, chance_pct, temp_max_f=None):
    """Return (category, basis), or (None, None) when there is no data at all.

    An hourly rain amount, when available, decides the category: the amount source already
    separates rain from snow, and a chance of precipitation says nothing about type. The chance
    is used only when no amount exists, and only if the period gets warm enough for rain.
    """
    if max_hourly_in is None and chance_pct is None:
        return None, None
    if max_hourly_in is None:
        warm = temp_max_f is None or temp_max_f > SNOW_MAX_TEMP_F
        return ("Mild" if warm and chance_pct >= CHANCE_THRESHOLD_PCT else "No"), "chance_only"
    amount = round(max_hourly_in, 4)  # strips float noise only, never changes the magnitude
    basis = "amount_only" if chance_pct is None else "amount_and_chance"
    if amount > RAIN_HEAVY_IN_PER_H:
        return "Heavy", basis
    if amount >= RAIN_MIN_IN_PER_H:
        return "Mild", basis
    return "No", basis


def snow_category(max_hourly_in, total_in, chance_pct, temp_min_f):
    """Return (category, basis), or (None, None) when there is no data at all.

    Same idea as rain: snowfall amounts decide when available. Without them, a chance of
    precipitation counts as possible snow only if the period gets to SNOW_MAX_TEMP_F or below.
    """
    if max_hourly_in is None and chance_pct is None:
        return None, None
    if max_hourly_in is None:
        cold = temp_min_f is not None and temp_min_f <= SNOW_MAX_TEMP_F
        return ("Mild" if cold and chance_pct >= CHANCE_THRESHOLD_PCT else "No"), "chance_only"
    basis = "amount_only" if chance_pct is None else "amount_and_chance"
    if round(max_hourly_in, 4) >= SNOW_HEAVY_IN_PER_H or round(total_in, 4) >= SNOW_HEAVY_TOTAL_IN:
        return "Heavy", basis
    if round(total_in, 4) >= SNOW_MIN_TOTAL_IN:
        return "Mild", basis
    return "No", basis


def visibility_level(miles: float) -> str:
    if miles < VISIBILITY_POOR_MI:
        return "poor"
    if miles <= VISIBILITY_REDUCED_MI:
        return "reduced"
    return "good"


def uv_level(uv: float) -> str:
    """WHO UV index scale."""
    if uv < 3:
        return "low"
    if uv < 6:
        return "moderate"
    if uv < 8:
        return "high"
    if uv < 11:
        return "very high"
    return "extreme"


# ---- choosing values ---------------------------------------------------------------------
def pick(field: str, hours: list[dt.datetime], sources: dict):
    """Values for the given UTC hours from the first source that covers all of them.

    Falls back to the source with the most hours if none covers all.
    Returns (values, source_name, complete); values is None when nothing is available.
    """
    best = (None, None, False)
    best_count = 0
    for name in SOURCE_ORDER[field]:
        series = (sources.get(name) or {}).get(field) or {}
        values = [series[h] for h in hours if h in series]
        if len(values) == len(hours):
            return values, name, True
        if len(values) > best_count:
            best, best_count = (values, name, False), len(values)
    return best


def _not_available(field: str, sources: dict) -> dict:
    names = SOURCE_ORDER[field]
    down = [n for n in names if sources.get(n) is None]
    if len(down) == len(names):
        reason = f"{' and '.join(names)} unavailable"
    else:
        reason = "No forecast value for this period"
    return {"status": "not_available", "reason": reason}


def _ok(source: str, complete: bool, **values) -> dict:
    fact = {"status": "ok", "source": source, **values}
    if not complete:
        fact["note"] = "Based on part of the period only"
    return fact


# ---- the seven items ---------------------------------------------------------------------
def temperature_fact(hours, sources):
    temps, src, complete = pick("temperature_f", hours, sources)
    if not temps:
        return _not_available("temperature_f", sources)
    feels, _, _ = pick("feels_like_f", hours, sources)
    return _ok(src, complete, low=round(min(temps)), high=round(max(temps)),
               feels_like_low=round(min(feels)) if feels else None, unit="°F")


def wind_fact(hours, sources):
    speeds, src, complete = pick("wind_mph", hours, sources)
    if not speeds:
        return _not_available("wind_mph", sources)
    gusts, _, _ = pick("gust_mph", hours, sources)
    return _ok(src, complete, sustained_max=round(max(speeds)),
               gust_max=round(max(gusts)) if gusts else None, unit="mph")


def visibility_fact(hours, sources):
    values, src, complete = pick("visibility_mi", hours, sources)
    if not values:
        return _not_available("visibility_mi", sources)
    lowest = min(values)
    return _ok(src, complete, lowest=round(lowest, 1), level=visibility_level(lowest), unit="miles")


def uv_fact(hours, sources, period):
    values, src, complete = pick("uv_index", hours, sources)
    if not values:
        return _not_available("uv_index", sources)
    peak = max(values)
    fact = _ok(src, complete, peak=round(peak, 1), level=uv_level(peak), scale="WHO UV index")
    if period == "night":
        fact["note"] = "No sun at night"
    return fact


def humidity_fact(hours, sources):
    values, src, complete = pick("humidity_pct", hours, sources)
    if not values:
        return _not_available("humidity_pct", sources)
    return _ok(src, complete, average=round(mean(values)), low=round(min(values)),
               high=round(max(values)), unit="%")


def _precip_inputs(field, hours, sources):
    amounts, amount_src, a_complete = pick(field, hours, sources)
    chances, chance_src, c_complete = pick("precip_chance_pct", hours, sources)
    max_hourly = max(amounts) if amounts else None
    total = sum(amounts) if amounts else None
    chance = max(chances) if chances else None
    used = [s for s in (chance_src, amount_src) if s]
    return max_hourly, total, chance, "+".join(dict.fromkeys(used)), a_complete and c_complete


def rain_fact(hours, sources):
    max_hourly, total, chance, src, complete = _precip_inputs("rain_in", hours, sources)
    temps, _, _ = pick("temperature_f", hours, sources)
    category, basis = rain_category(max_hourly, chance, max(temps) if temps else None)
    if category is None:
        return {"status": "not_available", "reason": "No rain amount or chance available"}
    fact = _ok(src, complete, category=category, basis=basis,
               chance_max=None if chance is None else round(chance),
               total=None if total is None else round(total, 2), unit="inch")
    if basis == "chance_only":
        fact["note"] = "Intensity unknown: no rain amount available"
    return fact


def snow_fact(hours, sources):
    max_hourly, total, chance, src, complete = _precip_inputs("snow_in", hours, sources)
    temps, _, _ = pick("temperature_f", hours, sources)
    category, basis = snow_category(max_hourly, total, chance, min(temps) if temps else None)
    if category is None:
        return {"status": "not_available", "reason": "No snow amount or chance available"}
    fact = _ok(src, complete, category=category, basis=basis,
               chance_max=None if chance is None else round(chance),
               total=None if total is None else round(total, 2), unit="inch")
    if basis == "chance_only":
        fact["note"] = "Intensity unknown: no snowfall amount available"
    return fact


# ---- one period, and the whole report ----------------------------------------------------
def build_period(period: str, date: dt.date, tz_name: str, now: dt.datetime, sources: dict) -> dict:
    """All seven items for one period, using only the hours that have not passed yet."""
    all_hours = period_hours(date, tz_name, period)
    local = remaining_hours(all_hours, now)
    if not local:
        return {"period": period, "status": "passed",
                "message": "This period has already passed."}
    hours = [to_utc(h) for h in local]
    return {
        "period": period,
        "status": "ok",
        "partial": len(local) < len(all_hours),
        "hours": len(local),
        "items": {
            "temperature": temperature_fact(hours, sources),
            "wind": wind_fact(hours, sources),
            "visibility": visibility_fact(hours, sources),
            "uv": uv_fact(hours, sources, period),
            "humidity": humidity_fact(hours, sources),
            "rain": rain_fact(hours, sources),
            "snow": snow_fact(hours, sources),
        },
    }


def build_facts(zip_code: str, place: dict, date: dt.date, tz_name: str, now: dt.datetime,
                nws: dict | None, open_meteo: dict | None) -> dict:
    """The facts document the weather data tier returns. JSON-serializable.

    nws / open_meteo are parsed series, or None when that source failed.
    """
    sources = {NWS: nws, OPEN_METEO: open_meteo}
    return {
        "zip": zip_code,
        "city": place["city"],
        "state": place["state"],
        "date": date.isoformat(),
        "time_zone": tz_name,
        "generated_at": now.astimezone(dt.timezone.utc).isoformat(),
        "sources": {name: ("ok" if data is not None else "unavailable") for name, data in sources.items()},
        "periods": {p: build_period(p, date, tz_name, now, sources) for p in ("morning", "night")},
        "attribution": ATTRIBUTION,
    }
