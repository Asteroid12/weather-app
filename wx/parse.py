"""Read the raw responses of the outside services into one normalized shape.

Each parser returns {field: {utc_hour: value}} in fixed units:
temperature_f, feels_like_f (°F), wind_mph, gust_mph (mph), humidity_pct, precip_chance_pct (%),
visibility_mi (miles), uv_index, rain_in, snow_in (inches). A field with no data is an empty dict,
never zeros.
"""
from __future__ import annotations

import datetime as dt
import re
from zoneinfo import ZoneInfo

UTC = dt.timezone.utc
DURATION = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?")


class ParseError(ValueError):
    """A response did not have the shape or units the code expects."""


# ---- Zippopotam ------------------------------------------------------------------------
def parse_zip_lookup(doc: dict) -> dict:
    """City, state and coordinates of the first place for a ZIP code."""
    try:
        place = doc["places"][0]
        return {
            "city": str(place["place name"]),
            "state": str(place["state abbreviation"]),
            "latitude": round(float(place["latitude"]), 4),
            "longitude": round(float(place["longitude"]), 4),
        }
    except (KeyError, IndexError, TypeError, ValueError) as err:
        raise ParseError(f"zip lookup: {err!r}")


# ---- NWS -------------------------------------------------------------------------------
def parse_points(doc: dict) -> dict:
    """The location's time zone and the URL of its raw grid data."""
    try:
        props = doc["properties"]
        return {"time_zone": str(props["timeZone"]), "grid_url": str(props["forecastGridData"])}
    except (KeyError, TypeError) as err:
        raise ParseError(f"nws points: {err!r}")


def parse_duration_hours(text: str) -> int:
    """ISO 8601 duration as whole hours: PT5H -> 5, P1D -> 24, P1DT6H -> 30."""
    match = DURATION.fullmatch(text)
    if not match or text in ("P", "PT"):
        raise ParseError(f"bad duration {text!r}")
    days, hours, minutes = (int(x) if x else 0 for x in match.groups())
    total = days * 24 + hours + (1 if minutes else 0)
    if total < 1:
        raise ParseError(f"empty duration {text!r}")
    return total


def parse_valid_time(text: str) -> tuple[dt.datetime, int]:
    """'2026-11-15T13:00:00+00:00/PT5H' -> (start in UTC, number of hours)."""
    start, sep, duration = text.partition("/")
    if not sep:
        raise ParseError(f"bad validTime {text!r}")
    try:
        start_dt = dt.datetime.fromisoformat(start)
    except ValueError:
        raise ParseError(f"bad validTime {text!r}")
    if start_dt.tzinfo is None:
        raise ParseError(f"validTime without offset {text!r}")
    return start_dt.astimezone(UTC), parse_duration_hours(duration)


NWS_CONVERT = {
    "wmoUnit:degC": lambda c: c * 9 / 5 + 32,
    "wmoUnit:km_h-1": lambda k: k * 0.621371,
    "wmoUnit:percent": lambda p: float(p),
}

NWS_FIELDS = {
    "temperature": "temperature_f",
    "apparentTemperature": "feels_like_f",
    "windSpeed": "wind_mph",
    "windGust": "gust_mph",
    "relativeHumidity": "humidity_pct",
    "probabilityOfPrecipitation": "precip_chance_pct",
}


def parse_nws_grid(doc: dict) -> dict[str, dict[dt.datetime, float]]:
    """Expand NWS run-length values (start + duration) into one value per UTC hour."""
    try:
        props = doc["properties"]
    except (KeyError, TypeError) as err:
        raise ParseError(f"nws grid: {err!r}")
    out: dict[str, dict[dt.datetime, float]] = {}
    for field, name in NWS_FIELDS.items():
        layer = props.get(field) or {}
        values = layer.get("values") or []
        series: dict[dt.datetime, float] = {}
        if values:
            convert = NWS_CONVERT.get(layer.get("uom"))
            if convert is None:
                raise ParseError(f"nws {field}: unexpected unit {layer.get('uom')!r}")
            for item in values:
                if item.get("value") is None:
                    continue
                start, hours = parse_valid_time(item["validTime"])
                for i in range(hours):
                    series[start + dt.timedelta(hours=i)] = convert(item["value"])
        out[name] = series
    return out


# ---- Open-Meteo ------------------------------------------------------------------------
# field -> (our name, expected unit, conversion)
OM_FIELDS = {
    "temperature_2m": ("temperature_f", "°F", float),
    "apparent_temperature": ("feels_like_f", "°F", float),
    "relative_humidity_2m": ("humidity_pct", "%", float),
    "wind_speed_10m": ("wind_mph", "mp/h", float),
    "wind_gusts_10m": ("gust_mph", "mp/h", float),
    "visibility": ("visibility_mi", "ft", lambda ft: ft / 5280),
    "uv_index": ("uv_index", "", float),
    "precipitation_probability": ("precip_chance_pct", "%", float),
    "snowfall": ("snow_in", "inch", float),
}


def parse_open_meteo(doc: dict) -> dict[str, dict[dt.datetime, float]]:
    """Open-Meteo times are local with no offset, so attach the response's time zone first."""
    try:
        tz = ZoneInfo(doc["timezone"])
        hourly, units = doc["hourly"], doc["hourly_units"]
        times = [dt.datetime.fromisoformat(t).replace(tzinfo=tz).astimezone(UTC) for t in hourly["time"]]
    except (KeyError, TypeError, ValueError) as err:
        raise ParseError(f"open-meteo: {err!r}")

    def series(field, convert, expected_unit):
        if field not in hourly:
            return {}
        if units.get(field) != expected_unit:
            raise ParseError(f"open-meteo {field}: unexpected unit {units.get(field)!r}")
        return {t: convert(v) for t, v in zip(times, hourly[field]) if v is not None}

    out = {name: series(field, convert, unit) for field, (name, unit, convert) in OM_FIELDS.items()}

    # Rain is the sum of large-scale rain and convective showers.
    rain = series("rain", float, "inch")
    showers = series("showers", float, "inch")
    out["rain_in"] = {t: rain[t] + showers.get(t, 0.0) for t in rain}
    return out
