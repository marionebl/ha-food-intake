"""Tests for food_intake.set_day_logged and its effect on the budget and responses."""

from __future__ import annotations

from unittest.mock import AsyncMock

import probatio
import pytest

from homeassistant.core import HomeAssistant

from datetime import timedelta

from custom_components.food_intake.storage import make_entry

from .conftest import call, local
from .test_status import _steady_weights

pytestmark = pytest.mark.usefixtures("setup")


async def _seed_store(setup, day_21_kcal: int) -> None:
    """Days 1 to 20 back at 2000 kcal and day 21 back as given, straight into the store.

    Logging would compute and lock today's TDEE before all days are in.
    """
    for n in range(1, 22):
        entry = make_entry(
            food="day total", kcal=2000 if n < 21 else day_21_kcal, color="yellow", source="manual",
            ts=local(2026, 11, 28, 12) - timedelta(days=n),
        )
        await setup.runtime_data.manager.store.async_add_entry(entry)
    await setup.runtime_data.manager._changed()  # drop the start estimate cached at setup


async def _log(hass: HomeAssistant, food: str, kcal: int, **extra) -> dict:
    return (await call(hass, "log", food=food, kcal=kcal, color="green", **extra))["entry"]


async def test_exclude_and_include_round_trip(hass: HomeAssistant) -> None:
    assert (await call(hass, "status"))["day_logged"] is True

    assert await call(hass, "set_day_logged", logged=False) == {"date": "2026-11-28", "logged": False}
    assert (await call(hass, "status"))["day_logged"] is False

    assert await call(hass, "set_day_logged", logged=True) == {"date": "2026-11-28", "logged": True}
    assert (await call(hass, "status"))["day_logged"] is True


async def test_explicit_date_only_affects_that_day(hass: HomeAssistant) -> None:
    assert await call(hass, "set_day_logged", date="2026-11-20", logged=False) == {
        "date": "2026-11-20", "logged": False,
    }
    assert (await call(hass, "status", date="2026-11-20"))["day_logged"] is False
    assert (await call(hass, "status"))["day_logged"] is True


async def test_default_date_is_the_tracker_day_with_the_04_00_boundary(hass: HomeAssistant, freezer) -> None:
    freezer.move_to("2026-11-29 02:30:00+01:00")
    assert (await call(hass, "set_day_logged", logged=False))["date"] == "2026-11-28"
    freezer.move_to("2026-11-29 04:30:00+01:00")
    assert (await call(hass, "set_day_logged", logged=False))["date"] == "2026-11-29"


async def test_logged_is_required(hass: HomeAssistant) -> None:
    with pytest.raises(probatio.Invalid):
        await call(hass, "set_day_logged")
    with pytest.raises(probatio.Invalid):
        await call(hass, "set_day_logged", logged="maybe")


async def test_the_coordinator_is_refreshed(hass: HomeAssistant, setup) -> None:
    refresh = AsyncMock()
    setup.runtime_data.manager.on_change = refresh
    await call(hass, "set_day_logged", logged=False)
    refresh.assert_awaited_once()


async def test_adaptive_tdee_ignores_an_excluded_day(hass: HomeAssistant, weights: list, setup) -> None:
    _steady_weights(weights, days=29)
    await call(hass, "set_day_logged", date="2026-11-07", logged=False)  # 21 days back
    await _seed_store(setup, 6000)

    status = await call(hass, "status")
    assert status["tdee_source"] == "adaptive"
    assert status["tdee"] == pytest.approx(2000, abs=1)


async def test_without_the_exclusion_that_day_counts(hass: HomeAssistant, weights: list, setup) -> None:
    _steady_weights(weights, days=29)
    await _seed_store(setup, 6000)

    assert (await call(hass, "status"))["tdee"] == pytest.approx((20 * 2000 + 6000) / 21, abs=1)


async def test_list_entries_has_a_days_map_for_every_day_in_the_range(hass: HomeAssistant) -> None:
    await _log(hass, "a", 100, when="2026-11-25T12:00:00")
    await _log(hass, "b", 120, when="2026-11-26T22:00:00")
    await _log(hass, "late", 80, when="2026-11-27T02:00:00")  # still the 26th
    await _log(hass, "c", 300, when="2026-11-28T08:00:00")
    await call(hass, "set_day_logged", date="2026-11-26", logged=False)

    resp = await call(hass, "list_entries", start="2026-11-25", end="2026-11-28")

    assert resp["days"] == {
        "2026-11-25": {"logged": True, "kcal": 100, "water_ml": 0, "fast": False, "sick": False},
        "2026-11-26": {"logged": False, "kcal": 200, "water_ml": 0, "fast": False, "sick": False},
        "2026-11-27": {"logged": True, "kcal": 0, "water_ml": 0, "fast": False, "sick": False},
        "2026-11-28": {"logged": True, "kcal": 300, "water_ml": 0, "fast": False, "sick": False},
    }
    assert len(resp["entries"]) == 4


async def test_list_entries_days_default_to_today(hass: HomeAssistant) -> None:
    resp = await call(hass, "list_entries")
    assert resp["days"] == {"2026-11-28": {"logged": True, "kcal": 0, "water_ml": 0, "fast": False, "sick": False}}


async def test_logging_on_an_excluded_day_still_works_and_speech_is_unchanged(hass: HomeAssistant) -> None:
    await _log(hass, "soup", 300)
    before = await call(hass, "status")

    await call(hass, "set_day_logged", logged=False)
    entry = await _log(hass, "bread", 200)
    after = await call(hass, "status")

    assert entry["kcal"] == 200
    assert after["eaten"] == 500
    assert before["day_logged"] is True and after["day_logged"] is False
    assert after["speech"] == "1,400 kilocalories left today."
    for word in ("logged", "mark", "exclude"):
        assert word not in after["speech"].lower()


async def test_status_speech_is_the_same_for_an_excluded_day(hass: HomeAssistant) -> None:
    await _log(hass, "soup", 300)
    speech = (await call(hass, "status"))["speech"]
    await call(hass, "set_day_logged", logged=False)
    assert (await call(hass, "status"))["speech"] == speech
