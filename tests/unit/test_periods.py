import datetime as dt

from wx.periods import local_today, period_hours, remaining_hours, to_utc

UTC = dt.timezone.utc


def test_morning_and_night_have_six_hours():
    for period in ("morning", "night"):
        assert len(period_hours(dt.date(2026, 11, 17), "America/Chicago", period)) == 6


def test_chicago_morning_in_utc():
    first = period_hours(dt.date(2026, 11, 17), "America/Chicago", "morning")[0]
    assert to_utc(first) == dt.datetime(2026, 11, 17, 12, tzinfo=UTC)


def test_daylight_saving_ends_2026_11_01():
    before = period_hours(dt.date(2026, 10, 31), "America/Chicago", "morning")[0]
    after = period_hours(dt.date(2026, 11, 1), "America/Chicago", "morning")[0]
    assert before.utcoffset() == dt.timedelta(hours=-5)
    assert after.utcoffset() == dt.timedelta(hours=-6)


def test_daylight_saving_starts_2027_03_14():
    before = period_hours(dt.date(2027, 3, 13), "America/Chicago", "night")[0]
    after = period_hours(dt.date(2027, 3, 14), "America/Chicago", "night")[0]
    assert before.utcoffset() == dt.timedelta(hours=-6)
    assert after.utcoffset() == dt.timedelta(hours=-5)


def test_phoenix_has_no_daylight_saving():
    for day in (dt.date(2026, 7, 1), dt.date(2026, 12, 1)):
        assert period_hours(day, "America/Phoenix", "morning")[0].utcoffset() == dt.timedelta(hours=-7)


def test_hours_are_consecutive_on_dst_day():
    hours = [to_utc(h) for h in period_hours(dt.date(2026, 11, 1), "America/Chicago", "night")]
    assert all(b - a == dt.timedelta(hours=1) for a, b in zip(hours, hours[1:]))


def test_remaining_hours_keeps_the_hour_in_progress():
    hours = period_hours(dt.date(2026, 11, 17), "America/Chicago", "morning")
    now = hours[3] + dt.timedelta(minutes=30)          # 09:30 local
    assert remaining_hours(hours, now) == hours[3:]
    assert remaining_hours(hours, hours[-1] + dt.timedelta(hours=1)) == []


def test_local_today_uses_the_location_not_utc():
    now = dt.datetime(2026, 11, 18, 3, tzinfo=UTC)       # 21:00 the day before in Chicago
    assert local_today("America/Chicago", now) == dt.date(2026, 11, 17)
    assert local_today("UTC", now) == dt.date(2026, 11, 18)
