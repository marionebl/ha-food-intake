"""Tests for the 04:00 day boundary."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from homeassistant.util import dt as dt_util

from custom_components.food_intake.days import day_bounds, day_of


@pytest.fixture(autouse=True)
def _tz():
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/Berlin"))
    yield
    dt_util.set_default_time_zone(dt_util.UTC)


def _local(*args: int) -> datetime:
    return datetime(*args, tzinfo=dt_util.get_default_time_zone())


def test_late_snack_belongs_to_evening_before() -> None:
    assert day_of(_local(2026, 11, 28, 1, 30)) == date(2026, 11, 27)


def test_four_oclock_starts_the_new_day() -> None:
    assert day_of(_local(2026, 11, 28, 3, 59)) == date(2026, 11, 27)
    assert day_of(_local(2026, 11, 28, 4, 0)) == date(2026, 11, 28)


def test_utc_timestamps_are_converted_to_local_time() -> None:
    # 02:30 UTC is 03:30 in Berlin in winter.
    assert day_of(datetime(2026, 11, 28, 2, 30, tzinfo=dt_util.UTC)) == date(2026, 11, 27)


def test_day_bounds() -> None:
    start, end = day_bounds(date(2026, 11, 28))
    assert start == _local(2026, 11, 28, 4)
    assert end == _local(2026, 11, 29, 4)
