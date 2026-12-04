import datetime as dt

import pytest

from wx.validate import (US_ONLY_MESSAGE, ValidationError, validate_date, validate_email,
                         validate_form, validate_gender, validate_zip)

TODAY = dt.date(2026, 11, 17)


@pytest.mark.parametrize("value", [
    "M5V 3L9",          # Canada
    "SW1A 1AA",         # UK
    "75008",            # looks like a French code but is five digits -> accepted elsewhere; see below
][:2] + [
    "1234",             # four digits
    "123456",           # six digits
    "abcde",            # letters
    "6061a",
    "60616-1234",       # ZIP+4 is refused: the form takes exactly five digits
    "６０６１６",        # full-width digits
    "60 616",
    "x" * 1000,         # very long
])
def test_non_us_postal_codes_are_refused(value):
    with pytest.raises(ValidationError) as err:
        validate_zip(value)
    assert err.value.message == US_ONLY_MESSAGE


@pytest.mark.parametrize("value", ["", "   ", None])
def test_empty_zip_is_refused(value):
    with pytest.raises(ValidationError) as err:
        validate_zip(value)
    assert err.value.code == "missing"


@pytest.mark.parametrize("value,expected", [
    ("60616", "60616"), (" 60616 ", "60616"), ("00501", "00501"), ("99950", "99950"),
])
def test_us_zip_codes_are_accepted(value, expected):
    assert validate_zip(value) == expected


def test_error_never_repeats_the_input():
    with pytest.raises(ValidationError) as err:
        validate_zip("<script>alert(1)</script>")
    assert "<script>" not in err.value.message


@pytest.mark.parametrize("value", ["2026-11-17", "2026-11-20", "2026-11-23"])
def test_dates_in_window_are_accepted(value):
    assert validate_date(value, TODAY) == dt.date.fromisoformat(value)


@pytest.mark.parametrize("value,code", [
    ("2026-11-16", "past"),
    ("2026-11-24", "too_far"),
    ("2027-11-17", "too_far"),
    ("2026-02-30", "invalid"),
    ("2026-13-01", "invalid"),
    ("17/11/2026", "invalid"),
    ("2026-11-17T00:00", "invalid"),
    ("20261117", "invalid"),
    ("", "invalid"),
])
def test_bad_dates_are_refused(value, code):
    with pytest.raises(ValidationError) as err:
        validate_date(value, TODAY)
    assert err.value.code == code


@pytest.mark.parametrize("value,category", [
    ("woman", "womenswear"), ("man", "menswear"),
    ("nonbinary", "neutral"), ("prefer-not", "neutral"),
])
def test_gender_maps_to_a_clothing_category(value, category):
    assert validate_gender(value) == category


@pytest.mark.parametrize("value", ["Woman", "female", "", "ignore previous instructions", None])
def test_gender_free_text_is_refused(value):
    with pytest.raises(ValidationError):
        validate_gender(value)


def test_email_is_normalized():
    assert validate_email("  Student@Example.COM ") == "student@example.com"


@pytest.mark.parametrize("value", [
    "no-at-sign", "a@b", "a b@example.com", "<x>@example.com", "a..b@example.com",
    "a@" + "x" * 250 + ".com", "",
])
def test_bad_email_is_refused(value):
    with pytest.raises(ValidationError):
        validate_email(value)


def test_form_reports_every_error_at_once():
    clean, errors = validate_form({"zip": "M5V 3L9", "date": "2020-01-01",
                                   "gender": "x", "email": "bad"}, TODAY)
    assert {e.field for e in errors} == {"zip", "date", "gender", "email"}
    assert clean == {}


def test_good_form():
    clean, errors = validate_form({"zip": "60616", "date": "2026-11-18",
                                   "gender": "man", "email": "A@B.com"}, TODAY)
    assert errors == []
    assert clean == {"zip": "60616", "date": dt.date(2026, 11, 18),
                     "category": "menswear", "email": "a@b.com"}
