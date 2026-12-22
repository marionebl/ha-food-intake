"""Tests for macro estimates, the macro split and its targets."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.food_intake import macros
from custom_components.food_intake.manager import FoodIntakeManager

from .conftest import REAL_REPLY_MACROS, REAL_SCHEDULE_MACROS, SHORTHAND, FakeAI, call

pytestmark = pytest.mark.usefixtures("setup")


async def _log(hass: HomeAssistant, food: str, kcal: int, **extra) -> dict:
    return (await call(hass, "log", food=food, kcal=kcal, color="green", **extra))["entry"]


def test_split_shares_and_positions() -> None:
    entries = [{"kcal": 1190, "protein_g": 80, "carbs_g": 150, "fat_g": 30}]
    result = macros.split(entries)
    assert result["grams"] == {"protein_g": 80, "carbs_g": 150, "fat_g": 30}
    assert result["share_pct"] == {"protein_g": 27, "carbs_g": 50, "fat_g": 23}
    assert result["position"] == {"protein_g": "below", "carbs_g": "above", "fat_g": "below"}


def test_split_counts_entries_without_macros() -> None:
    entries = [{"kcal": 300}, {"kcal": 0}, {"kcal": 100, "protein_g": 5, "carbs_g": 10, "fat_g": 2}]
    result = macros.split(entries)
    assert (result["entries_counted"], result["entries_missing"]) == (1, 1)


def test_split_of_nothing_has_no_position() -> None:
    assert macros.split([])["position"] == dict.fromkeys(macros.KEYS, "none")


async def test_fill_estimates_all_missing_entries_in_one_call(hass: HomeAssistant, ai: FakeAI) -> None:
    await _log(hass, "skyr", 130)
    await _log(hass, "toast", 250)
    ai.queue({"lines": "0|22|8|1; 1|9|45|3"})
    result = await call(hass, "macros")
    assert len(ai.tasks) == 1
    assert result["total"]["grams"] == {"protein_g": 31, "carbs_g": 53, "fat_g": 4}
    assert result["total"]["entries_missing"] == 0
    assert result["days"]["2026-11-28"]["entries_counted"] == 2


async def test_water_gets_zero_macros_without_ai(hass: HomeAssistant, ai: FakeAI) -> None:
    await call(hass, "log", food="water", amount=500, unit="ml")
    result = await call(hass, "macros")
    assert ai.tasks == []
    assert result["total"]["entries_counted"] == 1 and result["total"]["grams"]["fat_g"] == 0


async def test_known_protein_is_kept(hass: HomeAssistant, ai: FakeAI) -> None:
    entry = await _log(hass, "curry", 600)
    manager = hass.config_entries.async_entries("food_intake")[0].runtime_data.manager
    await manager.store.async_update_entry(entry["id"], {"protein_g": 33.0})
    ai.queue({"lines": "0|50|70|20"})
    result = await call(hass, "macros")
    assert result["total"]["grams"]["protein_g"] == 33


async def test_unreadable_answer_leaves_entries_missing(hass: HomeAssistant, ai: FakeAI) -> None:
    await _log(hass, "toast", 250)
    ai.queue({"lines": "nonsense; 0|1|2"})
    result = await call(hass, "macros")
    assert result["total"]["entries_missing"] == 1


async def test_fill_false_asks_nothing(hass: HomeAssistant, ai: FakeAI) -> None:
    await _log(hass, "toast", 250)
    result = await call(hass, "macros", fill=False)
    assert ai.tasks == [] and result["total"]["entries_missing"] == 1


async def test_range_gives_each_day(hass: HomeAssistant, ai: FakeAI) -> None:
    await _log(hass, "toast", 250, when="2026-11-27T09:00:00")
    await _log(hass, "skyr", 130)
    ai.queue({"lines": "0|9|45|3; 1|22|8|1"})
    result = await call(hass, "macros", start="2026-11-27", end="2026-11-28")
    assert set(result["days"]) == {"2026-11-27", "2026-11-28"}
    assert result["total"]["grams"]["protein_g"] == 31
    assert "2026-11-27 to 2026-11-28" in result["speech"]


async def test_status_and_sensors_show_the_split(hass: HomeAssistant, ai: FakeAI) -> None:
    await _log(hass, "skyr", 130)
    ai.queue({"lines": "0|22|8|1"})
    await call(hass, "macros")
    await hass.async_block_till_done()
    state = hass.states.get("sensor.food_intake_protein_today")
    assert state.state == "22.0"
    assert state.attributes["target_low_g"] == 142  # 30 percent of the 1900 kcal budget, 142.5 g
    assert state.attributes["position"] == "above"
    assert hass.states.get("sensor.food_intake_protein_share").state == "68"
    assert (await call(hass, "status"))["macros"]["grams"]["protein_g"] == 22


async def test_speech_spells_out_units(hass: HomeAssistant, ai: FakeAI) -> None:
    await _log(hass, "skyr", 130)
    ai.queue({"lines": "0|22|8|1"})
    speech = (await call(hass, "macros"))["speech"]
    assert not SHORTHAND.search(speech), speech


async def test_correcting_kcal_clears_macros_and_the_next_fill_estimates_again(hass: HomeAssistant, ai: FakeAI) -> None:
    entry = await _log(hass, "skyr", 130)
    ai.queue({"lines": "0|22|8|1"})
    await call(hass, "macros")
    status = await call(hass, "update_entry", entry_id=entry["id"], kcal=260)
    assert "carbs_g" not in status["entries"][0] and "protein_g" not in status["entries"][0]
    ai.queue({"lines": "0|44|16|2"})
    assert (await call(hass, "macros"))["total"]["grams"]["protein_g"] == 44


async def test_a_note_keeps_macros(hass: HomeAssistant, ai: FakeAI) -> None:
    entry = await _log(hass, "skyr", 130)
    ai.queue({"lines": "0|22|8|1"})
    await call(hass, "macros")
    status = await call(hass, "update_entry", entry_id=entry["id"], note="breakfast")
    assert status["entries"][0]["protein_g"] == 22


async def test_log_schedules_one_estimate_after_the_delay(hass: HomeAssistant, ai: FakeAI, freezer) -> None:
    with patch.object(FoodIntakeManager, "_schedule_macros", REAL_SCHEDULE_MACROS):
        await _log(hass, "skyr", 130)
        await _log(hass, "toast", 250)
    assert ai.tasks == []
    ai.queue({"lines": "0|22|8|1; 1|9|45|3"})
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert len(ai.tasks) == 1
    assert hass.states.get("sensor.food_intake_protein_today").state == "31.0"


async def test_failed_background_estimate_is_logged_not_raised(hass: HomeAssistant, ai: FakeAI, freezer) -> None:
    from homeassistant.exceptions import HomeAssistantError

    with patch.object(FoodIntakeManager, "_schedule_macros", REAL_SCHEDULE_MACROS):
        await _log(hass, "skyr", 130)
    ai.queue(HomeAssistantError("down"))
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert (await call(hass, "macros", fill=False))["total"]["entries_missing"] == 1


async def test_range_longer_than_limit_is_refused(hass: HomeAssistant) -> None:
    from homeassistant.exceptions import ServiceValidationError

    with pytest.raises(ServiceValidationError):
        await call(hass, "macros", start="2026-01-01", end="2026-11-28")


async def test_log_reply_already_has_the_macros(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({"lines": "0|22|8|1"})
    with patch.object(FoodIntakeManager, "_estimate_macros_for_reply", REAL_REPLY_MACROS):
        reply = await call(hass, "log", food="skyr", kcal=130, color="green")
    assert reply["today"]["macros"]["grams"]["protein_g"] == 22


async def test_failed_estimate_does_not_fail_the_log(hass: HomeAssistant, ai: FakeAI) -> None:
    from homeassistant.exceptions import HomeAssistantError

    ai.queue(HomeAssistantError("down"))
    with patch.object(FoodIntakeManager, "_estimate_macros_for_reply", REAL_REPLY_MACROS):
        reply = await call(hass, "log", food="skyr", kcal=130, color="green")
    assert reply["today"]["macros"]["entries_missing"] == 1
