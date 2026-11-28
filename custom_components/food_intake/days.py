"""The tracking day runs from 04:00 to 04:00 local time."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from homeassistant.util import dt as dt_util

from .const import DAY_START_HOUR


def day_of(ts: datetime) -> date:
    """Return the tracking day a timestamp belongs to."""
    return (dt_util.as_local(ts) - timedelta(hours=DAY_START_HOUR)).date()


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """Return the local [start, end) of a tracking day."""
    tz = dt_util.get_default_time_zone()
    start = datetime.combine(day, time(DAY_START_HOUR), tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time(DAY_START_HOUR), tzinfo=tz)
    return start, end
