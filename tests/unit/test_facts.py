import datetime as dt

import pytest

from wx.facts import (NWS, OPEN_METEO, build_facts, build_period, rain_category, snow_category,
                      uv_level, visibility_level)
from wx.parse import parse_nws_grid, parse_open_meteo
from wx.periods import period_hours, to_utc

UTC = dt.timezone.utc
DAY = dt.date(2026, 11, 18)
TZ = "America/Chicago"
EARLY = dt.datetime(2026, 11, 17, 12, tzinfo=UTC)   # before the day starts in Chicago
PLACE = {"city": "Chicago", "state": "IL"}


# ---- rain thresholds ---------------------------------------------------------------------
@pytest.mark.parametrize("hourly,expected", [
    (0.31, "Heavy"),
    (0.30, "Mild"),        # exactly on the threshold is not heavy (heavy is above 0.30)
    (0.29, "Mild"),
    (0.01, "Mild"),
    (0.009, "No"),         # just below the wet threshold, must not be rounded up
    (0.0, "No"),
])
def test_rain_amount_decides(hourly, expected):
    assert rain_category(hourly, 80) == (expected, "amount_and_chance")


def test_rain_chance_does_not_override_a_dry_amount():
    assert rain_category(0.0, 90)[0] == "No"


@pytest.mark.parametrize("chance,temp_max,expected", [
    (29, 50, "No"), (30, 50, "Mild"), (100, 50, "Mild"),
    (80, 34, "No"),        # never above freezing range: precipitation would be snow
    (80, 35, "Mild"),
    (80, None, "Mild"),    # no temperature: assume rain is possible
])
def test_rain_chance_only(chance, temp_max, expected):
    assert rain_category(None, chance, temp_max) == (expected, "chance_only")


def test_rain_amount_only():
    assert rain_category(0.5, None) == ("Heavy", "amount_only")
    assert rain_category(0.0, None) == ("No", "amount_only")


def test_rain_no_data():
    assert rain_category(None, None) == (None, None)


def test_rain_float_noise_on_threshold():
    assert rain_category(0.30000000004, 80)[0] == "Mild"


# ---- snow thresholds ---------------------------------------------------------------------
@pytest.mark.parametrize("hourly,total,expected", [
    (1.0, 1.0, "Heavy"),     # exactly 1 in/h is heavy
    (0.99, 2.0, "Mild"),
    (0.5, 3.0, "Heavy"),     # exactly 3 in in the period is heavy
    (0.5, 2.99, "Mild"),
    (0.05, 0.1, "Mild"),     # exactly 0.1 in total
    (0.05, 0.09, "No"),
    (0.0, 0.0, "No"),
])
def test_snow_amount_decides(hourly, total, expected):
    assert snow_category(hourly, total, 90, 20) == (expected, "amount_and_chance")


def test_snow_chance_does_not_override_zero_amount():
    assert snow_category(0.0, 0.0, 90, 20)[0] == "No"


@pytest.mark.parametrize("chance,temp_min,expected", [
    (30, 34, "Mild"),        # exactly 34 F counts as cold enough
    (30, 35, "No"),
    (29, 20, "No"),
    (60, None, "No"),        # no temperature: cannot call it snow
])
def test_snow_chance_only(chance, temp_min, expected):
    assert snow_category(None, None, chance, temp_min) == (expected, "chance_only")


def test_snow_no_data():
    assert snow_category(None, None, None, 30) == (None, None)


# ---- levels ------------------------------------------------------------------------------
@pytest.mark.parametrize("miles,level", [(0.99, "poor"), (1.0, "reduced"), (3.0, "reduced"), (3.01, "good")])
def test_visibility_levels(miles, level):
    assert visibility_level(miles) == level


@pytest.mark.parametrize("uv,level", [(0, "low"), (2.9, "low"), (3, "moderate"), (5.9, "moderate"),
                                      (6, "high"), (8, "very high"), (10.9, "very high"), (11, "extreme")])
def test_uv_levels(uv, level):
    assert uv_level(uv) == level


# ---- aggregation with synthetic series -----------------------------------------------------
def _series(values, period="morning", day=DAY):
    hours = [to_utc(h) for h in period_hours(day, TZ, period)]
    return dict(zip(hours, values))


def _sources(nws=None, om=None):
    return {NWS: nws, OPEN_METEO: om}


def test_aggregation_values():
    nws = {
        "temperature_f": _series([30, 32, 35, 38, 40, 41]),
        "feels_like_f": _series([22, 25, 30, 33, 36, 38]),
        "wind_mph": _series([5, 8, 12, 10, 9, 7]),
        "gust_mph": _series([10, 15, 22, 18, 16, 12]),
        "humidity_pct": _series([80, 75, 70, 65, 60, 60]),
        "precip_chance_pct": _series([10, 20, 40, 40, 20, 10]),
    }
    om = {
        "visibility_mi": _series([9, 5, 2.5, 4, 8, 10]),
        "uv_index": _series([0, 0.5, 1.2, 2.1, 2.9, 2.4]),
        "rain_in": _series([0, 0, 0.02, 0.05, 0, 0]),
        "snow_in": _series([0, 0, 0, 0, 0, 0]),
    }
    p = build_period("morning", DAY, TZ, EARLY, _sources(nws, om))
    items = p["items"]
    assert p["status"] == "ok" and p["partial"] is False and p["hours"] == 6
    assert items["temperature"] == {"status": "ok", "source": NWS, "low": 30, "high": 41,
                                    "feels_like_low": 22, "unit": "°F"}
    assert items["wind"]["sustained_max"] == 12 and items["wind"]["gust_max"] == 22
    assert items["visibility"]["lowest"] == 2.5 and items["visibility"]["level"] == "reduced"
    assert items["uv"]["peak"] == 2.9 and items["uv"]["source"] == OPEN_METEO
    assert items["humidity"]["average"] == 68
    assert items["rain"]["category"] == "Mild" and items["rain"]["total"] == 0.07
    assert items["rain"]["source"] == "NWS+Open-Meteo"
    assert items["snow"]["category"] == "No"


def test_backup_source_is_used_and_labeled():
    om = {"temperature_f": _series([50] * 6), "feels_like_f": _series([48] * 6)}
    items = build_period("morning", DAY, TZ, EARLY, _sources(nws={"temperature_f": {}}, om=om))["items"]
    assert items["temperature"]["source"] == OPEN_METEO


def test_missing_value_is_not_available_never_zero():
    items = build_period("morning", DAY, TZ, EARLY, _sources(nws={}, om={}))["items"]
    for name in ("temperature", "wind", "visibility", "uv", "humidity"):
        assert items[name]["status"] == "not_available"
        assert "low" not in items[name] and "peak" not in items[name]
    assert items["rain"]["status"] == "not_available"


def test_open_meteo_down_gives_reason_and_chance_only_rain():
    nws = {"temperature_f": _series([40] * 6), "precip_chance_pct": _series([60] * 6)}
    items = build_period("morning", DAY, TZ, EARLY, _sources(nws=nws, om=None))["items"]
    assert items["visibility"] == {"status": "not_available", "reason": "Open-Meteo unavailable"}
    assert items["uv"]["reason"] == "Open-Meteo unavailable"
    assert items["rain"]["category"] == "Mild" and items["rain"]["basis"] == "chance_only"
    assert "Intensity unknown" in items["rain"]["note"]


def test_partial_coverage_is_noted():
    om = {"uv_index": dict(list(_series([1, 2, 3, 4, 5, 6]).items())[:3])}
    items = build_period("morning", DAY, TZ, EARLY, _sources(nws={}, om=om))["items"]
    assert items["uv"]["peak"] == 3 and items["uv"]["note"] == "Based on part of the period only"


def test_night_uv_is_labeled():
    om = {"uv_index": _series([0] * 6, period="night")}
    items = build_period("night", DAY, TZ, EARLY, _sources(om=om))["items"]
    assert items["uv"]["note"] == "No sun at night"


def test_passed_and_partial_periods():
    now = dt.datetime(2026, 11, 18, 15, 30, tzinfo=UTC)      # 09:30 in Chicago
    morning = build_period("morning", DAY, TZ, now, _sources(nws={}, om={}))
    assert morning["partial"] is True and morning["hours"] == 3
    late = dt.datetime(2026, 11, 18, 20, tzinfo=UTC)          # 14:00 in Chicago
    assert build_period("morning", DAY, TZ, late, _sources())["status"] == "passed"
    assert build_period("night", DAY, TZ, late, _sources())["status"] == "ok"


# ---- real recorded data end to end ------------------------------------------------------------
def test_build_facts_on_real_fixtures(fixture):
    nws = parse_nws_grid(fixture("nws_griddata_60616.json"))
    om = parse_open_meteo(fixture("openmeteo_60616.json"))
    now = dt.datetime(2026, 11, 15, 20, tzinfo=UTC)
    facts = build_facts("60616", PLACE, dt.date(2026, 11, 16), TZ, now, nws, om)
    assert facts["sources"] == {NWS: "ok", OPEN_METEO: "ok"}
    for period in ("morning", "night"):
        items = facts["periods"][period]["items"]
        assert all(item["status"] == "ok" for item in items.values()), (period, items)
        assert items["temperature"]["source"] == NWS
        assert items["visibility"]["source"] == OPEN_METEO
        assert items["rain"]["category"] in ("Heavy", "Mild", "No")


def test_day_seven_uses_open_meteo_for_amounts(fixture):
    nws = parse_nws_grid(fixture("nws_griddata_60616.json"))
    om = parse_open_meteo(fixture("openmeteo_60616.json"))
    now = dt.datetime(2026, 11, 15, 20, tzinfo=UTC)
    items = build_facts("60616", PLACE, dt.date(2026, 11, 21), TZ, now, nws, om)["periods"]["morning"]["items"]
    assert items["rain"]["status"] == "ok" and items["rain"]["total"] is not None
    assert items["snow"]["status"] == "ok"
