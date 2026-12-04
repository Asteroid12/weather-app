import copy

from tests.unit.test_advice import GOOD, _facts
from wx.render import render_html, render_text, show_fact


def _report(**extra):
    report = _facts()
    report["attribution"] = ["Forecast data from the National Weather Service (weather.gov)"]
    report["advice"] = copy.deepcopy(GOOD)
    report["advice_source"] = "gemini"
    report.update(extra)
    return report


def test_all_ten_rows_both_periods():
    html = render_html(_report())
    for label in ("Temperature", "Wind speed", "Visibility", "UV", "Humidity", "Rain", "Snow",
                  "Suggested road conditions", "Suggested dressing", "Suggested accessories to carry"):
        assert label in html
    assert "Morning" in html and "Night" in html


def test_hostile_text_is_escaped():
    report = _report(city="<script>alert(1)</script>")
    report["advice"]["morning"]["road"] = "<img src=x onerror=alert(1)>"
    html = render_html(report)
    assert "<script>" not in html and "<img" not in html
    assert "&lt;script&gt;" in html and "&lt;img" in html


def test_not_available_shows_reason():
    text = show_fact("uv", {"status": "not_available", "reason": "Open-Meteo unavailable"})
    assert text == "Not available (Open-Meteo unavailable)"


def test_missing_value_is_not_zero():
    assert "0" not in show_fact("wind", {"status": "not_available", "reason": "No forecast value"})


def test_fallback_is_labeled():
    html = render_html(_report(advice_source="fallback"))
    assert "Rule-based (Gemini unavailable)" in html


def test_sources_are_shown():
    assert "Source: NWS" in render_html(_report())


def test_passed_period_message():
    report = _report()
    report["periods"]["morning"] = {"status": "passed", "message": "This period has already passed."}
    report["advice"].pop("morning")
    assert "This period has already passed." in render_html(report)


def test_plain_text_email():
    text = render_text(_report())
    assert "Temperature\n  Morning: 28 to 34 °F (feels like 20 °F)" in text
    assert "  Night:" in text and "<" not in text
