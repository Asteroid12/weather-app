"""Morning and Night windows in the local time of the ZIP's location."""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

UTC = dt.timezone.utc

# Start hour (inclusive) and end hour (exclusive), local time. Night ends at midnight.
PERIODS = {"morning": (6, 12), "night": (18, 24)}


def period_hours(date: dt.date, tz_name: str, period: str) -> list[dt.datetime]:
    """The local start of each hour in the period, as time-zone-aware datetimes.

    zoneinfo applies the right offset for that date, so daylight saving changes are handled.
    US changes happen at 02:00, which is outside both periods, so no hour is skipped or repeated.
    """
    tz = ZoneInfo(tz_name)
    start, end = PERIODS[period]
    return [dt.datetime(date.year, date.month, date.day, hour, tzinfo=tz) for hour in range(start, end)]


def remaining_hours(hours: list[dt.datetime], now: dt.datetime) -> list[dt.datetime]:
    """Drop hours that have fully passed. An hour already in progress is kept."""
    return [h for h in hours if h + dt.timedelta(hours=1) > now]


def local_today(tz_name: str, now: dt.datetime) -> dt.date:
    """Today's date at the location (not the server's date)."""
    return now.astimezone(ZoneInfo(tz_name)).date()


def to_utc(moment: dt.datetime) -> dt.datetime:
    """Every series is keyed by UTC hour, so local hours are converted before lookup."""
    return moment.astimezone(UTC)
