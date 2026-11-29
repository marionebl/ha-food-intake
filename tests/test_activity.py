"""Tests for the activity hint in the log reply."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from homeassistant.core import HomeAssistant

from custom_components.food_intake import feedback
from custom_components.food_intake.storage import make_entry

from .conftest import call, local
from .test_fasting import configure

pytestmark = pytest.mark.usefixtures("setup")

# Start budget 1900: the range is 1650 to 2000. Active kcal per minute at 86 kg:
# walk 3.3 * 86 * 3.5 / 200 = 4.97, bike 5.8 * 86 * 3.5 / 200 = 8.73.
OVER_100 = {"kcal": 2100}
WALK_BIKE_100 = (45, 25)


@pytest.fixture
def heavy(weights: list) -> list:
    weights.append((local(2026, 11, 28, 7), 86.0))
    return weights


async def log(hass: HomeAssistant, kcal: int, **extra: Any) -> dict[str, Any]:
    return await call(hass, "log", food="dinner", kcal=kcal, color="yellow", **extra)


async def seed_history(setup, after_noon: list[int], first_day: int = 20) -> None:
    """One complete day per value: 700 kcal at 08:00 and that many kcal at 13:00."""
    store = setup.runtime_data.manager.store
    for n, kcal in enumerate(after_noon):
        day = first_day + n
        for hour, value in ((8, 700), (13, kcal)):
            ts = local(2026, 11, day, hour)
            await store.async_add_entry(make_entry(food="x", kcal=value, color="yellow", source="manual", ts=ts))


# --- overshoot ------------------------------------------------------------------


async def test_overshoot_gives_walk_and_bike_minutes(hass: HomeAssistant, heavy) -> None:
    resp = await log(hass, 2100)

    assert resp["activity_hint"] == {
        "kind": "overshoot", "excess": 100, "active_kcal_needed": 200,
        "walk_minutes": 45, "bike_minutes": 25,
    }
    assert "You're 100 kilocalories over your range. That's about a 45-minute walk or a 25-minute bike ride." in resp["speech"]
    assert resp["speech"].endswith(resp["nudge"])
    assert resp["speech"].index("bike ride") < resp["speech"].index(resp["nudge"])
    assert (await call(hass, "status"))["activity_hint"] == resp["activity_hint"]


async def test_no_hint_inside_the_range(hass: HomeAssistant, heavy) -> None:
    resp = await log(hass, 2000)
    assert resp["activity_hint"] is None
    assert (await call(hass, "status"))["activity_hint"] is None


async def test_the_cap_is_600_kilocalories(hass: HomeAssistant, heavy) -> None:
    assert (await log(hass, 2600))["activity_hint"]["excess"] == 600
    await call(hass, "delete_entry", entry_id=(await call(hass, "list_entries"))["entries"][0]["id"])
    assert (await log(hass, 2601))["activity_hint"] is None


@pytest.mark.parametrize(
    ("weight", "walk", "bike"), [(86.0, 125, 70), (None, 130, 75)]  # none: the 80 kg fallback
)
async def test_minutes_follow_the_weight(hass: HomeAssistant, weights: list, weight, walk: int, bike: int) -> None:
    if weight:
        weights.append((local(2026, 11, 28, 7), weight))
    hint = (await log(hass, 2300))["activity_hint"]  # 300 over: 600 active kcal
    assert (hint["active_kcal_needed"], hint["walk_minutes"], hint["bike_minutes"]) == (600, walk, bike)


async def test_long_durations_are_spoken_as_hours(hass: HomeAssistant, heavy) -> None:
    resp = await log(hass, 2300)
    assert "That's about a walk of 2 hours 5 minutes or a bike ride of 1 hour 10 minutes." in resp["speech"]


async def test_after_21_00_it_says_tomorrow_morning(hass: HomeAssistant, heavy, freezer) -> None:
    freezer.move_to("2026-11-28 21:30:00+01:00")
    resp = await log(hass, 2100)
    assert "a 25-minute bike ride tomorrow morning." in resp["speech"]
    freezer.move_to("2026-11-28 20:59:00+01:00")
    await call(hass, "delete_entry", entry_id=resp["entry"]["id"])
    assert "tomorrow" not in (await log(hass, 2100))["speech"]


# --- projection after lunch -----------------------------------------------------------


async def test_projection_uses_the_median_after_this_time(hass: HomeAssistant, heavy, setup) -> None:
    await seed_history(setup, [300, 400, 500, 500, 500, 700, 900])  # median 500 after 12:00

    resp = await log(hass, 1600)  # 12:00 now; eaten 1600 + 500 = 2100, 100 over

    assert resp["activity_hint"] == {
        "kind": "projection", "excess": 100, "active_kcal_needed": 200,
        "walk_minutes": 45, "bike_minutes": 25,
    }
    assert (
        "At your usual pace you'd end about 100 kilocalories over your range. "
        "That's about a 45-minute walk or a 25-minute bike ride." in resp["speech"]
    )


async def test_no_projection_when_the_day_will_end_inside_the_range(hass: HomeAssistant, heavy, setup) -> None:
    await seed_history(setup, [500] * 6)
    assert (await log(hass, 1400))["activity_hint"] is None  # 1400 + 500 = 1900


async def test_projection_needs_five_days(hass: HomeAssistant, heavy, setup) -> None:
    await seed_history(setup, [500] * 4)
    assert (await log(hass, 1900))["activity_hint"] is None


async def test_incomplete_and_excluded_days_do_not_count(hass: HomeAssistant, heavy, setup) -> None:
    await seed_history(setup, [500] * 4)
    store = setup.runtime_data.manager.store
    await store.async_add_entry(make_entry(food="x", kcal=300, color="yellow", source="manual", ts=local(2026, 11, 24, 9)))
    await store.async_add_entry(make_entry(food="x", kcal=500, color="yellow", source="manual", ts=local(2026, 11, 25, 13)))
    await store.async_set_day_logged(local(2026, 11, 25).date(), False)
    assert (await log(hass, 1900))["activity_hint"] is None  # days 20..23 only


async def test_projection_only_between_11_and_15(hass: HomeAssistant, heavy, setup, freezer) -> None:
    await seed_history(setup, [500] * 6)
    freezer.move_to("2026-11-28 10:59:00+01:00")
    assert (await log(hass, 1900))["activity_hint"] is None
    freezer.move_to("2026-11-28 15:00:00+01:00")
    assert (await log(hass, 100))["activity_hint"] is None
    freezer.move_to("2026-11-28 11:00:00+01:00")
    assert (await log(hass, 100))["activity_hint"] is not None


async def test_the_median_is_taken_after_the_current_clock_time(hass: HomeAssistant, heavy, setup, freezer) -> None:
    await seed_history(setup, [500] * 6)
    freezer.move_to("2026-11-28 14:00:00+01:00")  # nothing was eaten after 14:00 on those days
    assert (await log(hass, 1900))["activity_hint"] is None
    assert (await log(hass, 200))["activity_hint"]["kind"] == "overshoot"


# --- exclusions -------------------------------------------------------------------------


async def test_a_drink_gets_no_hint_but_the_status_has_one(hass: HomeAssistant, heavy) -> None:
    await log(hass, 2100)
    resp = await call(hass, "log", food="water", amount=250, unit="ml")
    assert resp["activity_hint"] is None
    assert "bike ride" not in resp["speech"]
    assert (await call(hass, "status"))["activity_hint"]["kind"] == "overshoot"


async def test_a_backfilled_entry_gets_no_hint(hass: HomeAssistant, heavy) -> None:
    resp = await log(hass, 2100, when="2026-11-28T10:30:00")
    assert resp["activity_hint"] is None
    assert "bike ride" not in resp["speech"]
    assert (await call(hass, "status"))["activity_hint"]["excess"] == 100


async def test_an_entry_within_the_hour_still_counts(hass: HomeAssistant, heavy) -> None:
    assert (await log(hass, 2100, when="2026-11-28T11:15:00"))["activity_hint"] is not None


async def test_fast_days_get_no_hint(hass: HomeAssistant, heavy, setup, freezer) -> None:
    configure(hass, setup)
    freezer.move_to("2026-12-06 12:00:00+01:00")  # a fasting Sunday
    assert (await log(hass, 3000))["activity_hint"] is None
    assert (await call(hass, "status"))["activity_hint"] is None


# --- wording ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("walk", "bike", "text"),
    [
        (45, 25, "a 45-minute walk or a 25-minute bike ride"),
        (60, 55, "a walk of 1 hour or a 55-minute bike ride"),
        (80, 60, "a walk of 1 hour 20 minutes or a bike ride of 1 hour"),
        (120, 65, "a walk of 2 hours or a bike ride of 1 hour 5 minutes"),
    ],
)
def test_durations_are_worded(walk: int, bike: int, text: str) -> None:
    hint = {"kind": "overshoot", "excess": 1, "active_kcal_needed": 2, "walk_minutes": walk, "bike_minutes": bike}
    assert feedback.activity_speech(hint) == f"You're 1 kilocalorie over your range. That's about {text}."
    assert feedback.activity_speech(hint, tomorrow=True).endswith(f"{text} tomorrow morning.")


def test_the_projection_lead_is_different() -> None:
    hint = {"kind": "projection", "excess": 200, "active_kcal_needed": 400, "walk_minutes": 80, "bike_minutes": 45}
    assert feedback.activity_speech(hint).startswith("At your usual pace you'd end about 200 kilocalories over your range. ")
