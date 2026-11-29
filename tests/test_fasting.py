"""Tests for weekly fasting days."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from homeassistant.core import HomeAssistant

from custom_components.food_intake.storage import make_entry

from .conftest import call, local
from .test_status import _steady_weights

pytestmark = pytest.mark.usefixtures("setup")

SUNDAY_FASTS = {"fast_weekdays": ["sun"], "fast_start": "2026-12-06"}


def configure(hass: HomeAssistant, setup, **options) -> None:
    hass.config_entries.async_update_entry(setup, options=options or SUNDAY_FASTS)


def state(hass: HomeAssistant, key: str):
    return hass.states.get(f"sensor.food_intake_{key}")


@pytest.fixture
def fasting(hass: HomeAssistant, setup, freezer) -> None:
    """Sunday fasts from 2026-12-06 and "now" is that Sunday at noon."""
    configure(hass, setup)
    freezer.move_to("2026-12-06 12:00:00+01:00")


async def test_a_fast_day_is_flagged_in_the_status(hass: HomeAssistant, fasting) -> None:
    status = await call(hass, "status")
    assert status["fast_day"] is True
    assert status["range_position"] == "fasting"


@pytest.mark.parametrize("moment", ["2026-11-29 12:00", "2026-12-05 12:00", "2026-12-07 12:00", "2026-12-13 03:30"])
async def test_other_days_are_not_fast_days(hass: HomeAssistant, setup, freezer, moment: str) -> None:
    configure(hass, setup)
    freezer.move_to(f"{moment}:00+01:00")
    status = await call(hass, "status")
    assert status["fast_day"] is False
    assert status["range_position"] != "fasting"


async def test_the_fast_day_follows_the_04_00_boundary(hass: HomeAssistant, setup, freezer) -> None:
    configure(hass, setup)
    for moment, fast in [
        ("2026-12-06 03:30", False),  # still Saturday's tracker day
        ("2026-12-06 04:30", True),
        ("2026-12-07 02:00", True),  # Monday night still belongs to Sunday
        ("2026-12-07 04:30", False),
    ]:
        freezer.move_to(f"{moment}:00+01:00")
        assert (await call(hass, "status"))["fast_day"] is fast, moment


async def test_without_options_there_are_no_fast_days(hass: HomeAssistant, freezer) -> None:
    freezer.move_to("2026-12-06 12:00:00+01:00")
    assert (await call(hass, "status"))["fast_day"] is False


async def test_without_a_start_date_every_matching_weekday_fasts(hass: HomeAssistant, setup, freezer) -> None:
    configure(hass, setup, fast_weekdays=["sun"])
    freezer.move_to("2026-11-29 12:00:00+01:00")
    assert (await call(hass, "status"))["fast_day"] is True


async def test_fast_day_status_speech(hass: HomeAssistant, fasting, active: dict) -> None:
    active[date(2026, 12, 6)] = 400
    status = await call(hass, "status")
    assert status["speech"] == "Today is your fasting day."
    assert status["suggestions"] == []

    await call(hass, "log", food="broth", kcal=100, color="yellow")
    await call(hass, "log", food="fries", kcal=900, color="orange")
    speech = (await call(hass, "status"))["speech"]
    assert speech == "Today is your fasting day. You've had 1000 kilocalories so far."


async def test_fast_day_log_speech_has_no_range_line(hass: HomeAssistant, fasting) -> None:
    resp = await call(hass, "log", food="tea", kcal=20, color="yellow")
    assert resp["speech"] == f"Logged: tea, 20 kilocalories. {resp['nudge']}"  # the nudge applies on fast days too
    assert resp["nudge"].startswith("Nothing to drink logged today yet.")
    resp = await call(hass, "log", food="salad", kcal=100, color="green")
    assert resp["speech"].startswith("Logged: salad, 100 kilocalories. ")
    assert "Room" not in resp["speech"] and "range" not in resp["speech"]


async def test_budget_and_range_are_not_redistributed(hass: HomeAssistant, fasting) -> None:
    status = await call(hass, "status")
    assert (status["budget"], status["range_low"], status["range_high"]) == (1900, 1650, 2000)
    assert status["remaining"] == 1900
    assert state(hass, "budget").state == "1900"
    assert state(hass, "range_low").state == "1650"
    assert state(hass, "range_high").state == "2000"


async def test_range_position_sensor_says_fasting(hass: HomeAssistant, fasting) -> None:
    await call(hass, "log", food="tea", kcal=20, color="yellow")
    assert state(hass, "range_position").state == "fasting"
    assert state(hass, "range_position").attributes["options"] == ["below", "in", "above", "fasting"]


async def test_range_deviation_is_zero_inside_the_range_and_signed_outside(hass: HomeAssistant) -> None:
    assert state(hass, "range_deviation").state == "-1650"
    assert (await call(hass, "status"))["range_deviation"] == -1650
    await call(hass, "log", food="a", kcal=1000, color="yellow")
    assert state(hass, "range_deviation").state == "-650"
    await call(hass, "log", food="b", kcal=700, color="yellow")
    assert state(hass, "range_deviation").state == "0"
    await call(hass, "log", food="c", kcal=300, color="yellow")
    assert (await call(hass, "status"))["range_deviation"] == 0
    await call(hass, "log", food="d", kcal=100, color="yellow")
    assert state(hass, "range_deviation").state == "100"
    assert state(hass, "range_deviation").attributes["unit_of_measurement"] == "kcal"


async def test_range_deviation_is_zero_on_a_fast_day(hass: HomeAssistant, fasting) -> None:
    assert state(hass, "range_deviation").state == "0"
    await call(hass, "log", food="feast", kcal=3000, color="yellow")
    assert state(hass, "range_deviation").state == "0"
    assert (await call(hass, "status"))["range_deviation"] == 0


async def test_list_entries_marks_fast_days(hass: HomeAssistant, setup) -> None:
    configure(hass, setup)
    resp = await call(hass, "list_entries", start="2026-12-05", end="2026-12-07")
    assert {day: info["fast"] for day, info in resp["days"].items()} == {
        "2026-12-05": False, "2026-12-06": True, "2026-12-07": False,
    }
    assert resp["days"]["2026-12-06"] == {"logged": True, "kcal": 0, "water_ml": 0, "fast": True}


async def _seed(setup, skip: set[int]) -> None:
    """Days 1 to 20 back at 2000 kcal except the skipped ones, straight into the store."""
    for n in range(1, 21):
        if n in skip:
            continue
        ts = local(2026, 11, 28, 12) - timedelta(days=n)
        entry = make_entry(food="day total", kcal=2000, color="yellow", source="manual", ts=ts)
        await setup.runtime_data.manager.store.async_add_entry(entry)
    await setup.runtime_data.manager._changed()  # drop the start estimate cached at setup


# 2026-11-21 and 2026-11-14 are Saturdays, 7 and 14 days before the frozen "today".
SATURDAYS = {"fast_weekdays": ["sat"], "fast_start": "2026-11-14"}


async def test_fast_days_with_no_intake_count_in_the_adaptive_tdee(hass: HomeAssistant, setup, weights: list) -> None:
    _steady_weights(weights, days=29)
    configure(hass, setup, **SATURDAYS)
    await _seed(setup, {7, 14})
    status = await call(hass, "status")
    assert status["tdee_source"] == "adaptive"
    assert status["tdee"] == pytest.approx(1800, abs=1)  # 18 days at 2000 and 2 fast days at 0


async def test_without_fast_days_those_days_are_left_out(hass: HomeAssistant, setup, weights: list) -> None:
    _steady_weights(weights, days=29)
    await _seed(setup, {7, 14})
    assert (await call(hass, "status"))["tdee"] == pytest.approx(2000, abs=1)


async def test_an_excluded_fast_day_is_left_out(hass: HomeAssistant, setup, weights: list) -> None:
    _steady_weights(weights, days=29)
    configure(hass, setup, **SATURDAYS)
    await call(hass, "set_day_logged", date="2026-11-14", logged=False)
    await _seed(setup, {7, 14})
    assert (await call(hass, "status"))["tdee"] == pytest.approx(18 * 2000 / 19, abs=1)
