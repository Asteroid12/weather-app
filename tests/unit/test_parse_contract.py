"""Contract tests: real recorded responses fed to the parsing code."""
import copy
import datetime as dt

import pytest

from wx.parse import (ParseError, parse_duration_hours, parse_nws_grid, parse_open_meteo,
                      parse_points, parse_zip_lookup)

UTC = dt.timezone.utc


def test_zip_lookup(fixture):
    place = parse_zip_lookup(fixture("zip_60616.json"))
    assert place["state"] == "IL"
    assert place["city"]
    assert -90 <= place["latitude"] <= 90 and -180 <= place["longitude"] <= 180


def test_zip_lookup_bad_shape():
    with pytest.raises(ParseError):
        parse_zip_lookup({"places": []})


def test_points_give_time_zone_and_grid(fixture):
    points = parse_points(fixture("nws_points_60616.json"))
    assert points["time_zone"] == "America/Chicago"
    assert points["grid_url"].startswith("https://api.weather.gov/gridpoints/")
    assert parse_points(fixture("nws_points_85004.json"))["time_zone"] == "America/Phoenix"


@pytest.mark.parametrize("text,hours", [("PT1H", 1), ("PT5H", 5), ("P1D", 24), ("P1DT6H", 30)])
def test_durations(text, hours):
    assert parse_duration_hours(text) == hours


@pytest.mark.parametrize("text", ["", "P", "PT", "5H", "PT0H"])
def test_bad_durations(text):
    with pytest.raises(ParseError):
        parse_duration_hours(text)


def test_nws_grid_real_values(fixture):
    grid = parse_nws_grid(fixture("nws_griddata_60616.json"))
    # Recorded: 1.111 degC from 2026-11-15T13:00 UTC for one hour.
    assert round(grid["temperature_f"][dt.datetime(2026, 11, 15, 13, tzinfo=UTC)], 1) == 34.0
    for name in ("temperature_f", "feels_like_f", "wind_mph", "gust_mph",
                 "humidity_pct", "precip_chance_pct"):
        assert grid[name], f"{name} should have data"


def test_nws_run_length_values_are_expanded(fixture):
    grid = parse_nws_grid(fixture("nws_griddata_60616.json"))
    hours = sorted(grid["temperature_f"])
    assert all(b - a == dt.timedelta(hours=1) for a, b in zip(hours, hours[1:]))


def test_nws_missing_field_is_empty_not_zero(fixture):
    doc = copy.deepcopy(fixture("nws_griddata_60616.json"))
    doc["properties"]["windGust"]["values"] = []
    del doc["properties"]["relativeHumidity"]
    grid = parse_nws_grid(doc)
    assert grid["gust_mph"] == {} and grid["humidity_pct"] == {}
    assert grid["temperature_f"]


def test_nws_unexpected_unit_is_an_error(fixture):
    doc = copy.deepcopy(fixture("nws_griddata_60616.json"))
    doc["properties"]["temperature"]["uom"] = "wmoUnit:degF"
    with pytest.raises(ParseError):
        parse_nws_grid(doc)


def test_open_meteo_real_values(fixture):
    om = parse_open_meteo(fixture("openmeteo_60616.json"))
    assert len(om["temperature_f"]) == 168
    first = min(om["temperature_f"])
    assert first == dt.datetime(2026, 11, 15, 6, tzinfo=UTC)   # 00:00 Chicago (CST) is 06:00 UTC
    for name in ("visibility_mi", "uv_index", "rain_in", "snow_in"):
        assert len(om[name]) == 168, f"{name} should cover the whole week"
    noon = dt.datetime(2026, 11, 15, 18, tzinfo=UTC)            # 12:00 Chicago
    assert round(om["visibility_mi"][noon], 1) == 21.8          # recorded 115157.488 ft
    assert om["uv_index"][noon] == 2.9


def test_open_meteo_phoenix_offset(fixture):
    om = parse_open_meteo(fixture("openmeteo_85004.json"))
    assert min(om["temperature_f"]).hour == 7                   # 00:00 Phoenix (MST) is 07:00 UTC


def test_open_meteo_unexpected_unit_is_an_error(fixture):
    doc = copy.deepcopy(fixture("openmeteo_60616.json"))
    doc["hourly_units"]["temperature_2m"] = "°C"
    with pytest.raises(ParseError):
        parse_open_meteo(doc)


def test_open_meteo_missing_field_is_empty(fixture):
    doc = copy.deepcopy(fixture("openmeteo_60616.json"))
    del doc["hourly"]["uv_index"]
    assert parse_open_meteo(doc)["uv_index"] == {}
