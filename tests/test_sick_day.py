"""Tests for sick days: the flag, the switch, no nudges, no effect on the learned budget."""

from __future__ import annotations

from datetime import date
from typing import Any
from unittest.mock import AsyncMock

import probatio
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.food_intake import daily_log
from custom_components.food_intake.storage import FoodIntakeStore

from .conftest import FakeAI, Lists, call, local
from .test_days_log import _day_28, rollover, summary
from .test_fasting import configure
from .test_logged_days import _seed_store
from .test_status import _steady_weights

pytestmark = pytest.mark.usefixtures("setup")

SWITCH = "switch.food_intake_sick_today"
SICK_SPEECH = "Today is a sick day. Eat and drink what feels right."


async def sick(hass: HomeAssistant, value: bool = True, **extra: Any) -> dict[str, Any]:
    return await call(hass, "set_day_sick", sick=value, **extra)  # type: ignore[return-value]


async def switch(hass: HomeAssistant, action: str) -> None:
    await hass.services.async_call("switch", action, {"entity_id": SWITCH}, blocking=True)


def state(hass: HomeAssistant, entity_id: str):
    return hass.states.get(entity_id)


# --- storage and service ---------------------------------------------------------------------------------------------


async def test_a_day_is_not_sick_by_default(hass: HomeAssistant) -> None:
    assert (await call(hass, "status"))["sick_day"] is False


async def test_the_flag_round_trips_through_the_service(hass: HomeAssistant) -> None:
    assert await sick(hass) == {"date": "2026-11-28", "sick": True}
    assert (await call(hass, "status"))["sick_day"] is True
    assert await sick(hass, False) == {"date": "2026-11-28", "sick": False}
    assert (await call(hass, "status"))["sick_day"] is False


async def test_an_explicit_date_only_affects_that_day(hass: HomeAssistant) -> None:
    assert await sick(hass, date="2026-11-20") == {"date": "2026-11-20", "sick": True}
    assert (await call(hass, "status", date="2026-11-20"))["sick_day"] is True
    assert (await call(hass, "status"))["sick_day"] is False


async def test_the_default_date_follows_the_04_00_boundary(hass: HomeAssistant, freezer) -> None:
    freezer.move_to("2026-11-29 02:30:00+01:00")
    assert (await sick(hass))["date"] == "2026-11-28"
    freezer.move_to("2026-11-29 04:30:00+01:00")
    assert (await sick(hass))["date"] == "2026-11-29"


async def test_sick_is_required_and_a_boolean(hass: HomeAssistant) -> None:
    with pytest.raises(probatio.Invalid):
        await call(hass, "set_day_sick")
    with pytest.raises(probatio.Invalid):
        await call(hass, "set_day_sick", sick="maybe")


async def test_the_coordinator_is_refreshed(hass: HomeAssistant, setup) -> None:
    refresh = AsyncMock()
    setup.runtime_data.manager.on_change = refresh
    await sick(hass)
    refresh.assert_awaited_once()


async def test_the_flag_is_stored_and_reloaded(hass: HomeAssistant) -> None:
    await sick(hass, date="2026-11-20")
    again = FoodIntakeStore(hass)
    await again.async_load()
    assert again.is_sick(date(2026, 11, 20)) is True
    assert again.is_sick(date(2026, 11, 21)) is False


# --- the switch ------------------------------------------------------------------------------------------------------


async def test_the_switch_is_on_the_food_intake_device(hass: HomeAssistant, setup) -> None:
    entry = er.async_get(hass).async_get(SWITCH)
    assert entry is not None and entry.config_entry_id == setup.entry_id
    assert dr.async_get(hass).async_get(entry.device_id).name == "Food Intake"
    assert state(hass, SWITCH).attributes["friendly_name"] == "Food Intake Sick today"
    assert state(hass, SWITCH).state == "off"


async def test_the_switch_turns_the_flag_on_and_off(hass: HomeAssistant) -> None:
    await switch(hass, "turn_on")
    assert state(hass, SWITCH).state == "on"
    assert (await call(hass, "status"))["sick_day"] is True
    await switch(hass, "turn_off")
    assert state(hass, SWITCH).state == "off"
    assert (await call(hass, "status"))["sick_day"] is False


async def test_the_switch_follows_the_service(hass: HomeAssistant) -> None:
    await sick(hass)
    assert state(hass, SWITCH).state == "on"
    await sick(hass, False)
    assert state(hass, SWITCH).state == "off"


async def test_the_switch_ignores_other_days(hass: HomeAssistant) -> None:
    await sick(hass, date="2026-11-20")
    assert state(hass, SWITCH).state == "off"


async def test_the_switch_follows_the_rollover(hass: HomeAssistant, freezer) -> None:
    await switch(hass, "turn_on")
    freezer.move_to("2026-11-29 04:00:06+01:00")
    async_fire_time_changed(hass, local(2026, 11, 29, 4, 0, 6))
    await hass.async_block_till_done()
    assert state(hass, SWITCH).state == "off"

    await switch(hass, "turn_on")
    assert (await call(hass, "status", date="2026-11-29"))["sick_day"] is True
    assert (await call(hass, "status", date="2026-11-28"))["sick_day"] is True  # yesterday keeps its flag


# --- the adaptive budget ---------------------------------------------------------------------------------------------


async def test_adaptive_tdee_ignores_a_sick_day(hass: HomeAssistant, weights: list, setup) -> None:
    _steady_weights(weights, days=29)
    await sick(hass, date="2026-11-07")  # 21 days back, marked logged by default
    await _seed_store(setup, 6000)

    status = await call(hass, "status")
    assert status["tdee_source"] == "adaptive"
    assert status["tdee"] == pytest.approx(2000, abs=1)


async def test_a_sick_day_marked_not_logged_is_left_out_once(hass: HomeAssistant, weights: list, setup) -> None:
    _steady_weights(weights, days=29)
    await call(hass, "set_day_logged", date="2026-11-07", logged=False)
    await sick(hass, date="2026-11-07")
    await _seed_store(setup, 6000)

    assert (await call(hass, "status"))["tdee"] == pytest.approx(2000, abs=1)


async def test_a_day_that_is_no_longer_sick_counts_again(hass: HomeAssistant, weights: list, setup) -> None:
    _steady_weights(weights, days=29)
    await sick(hass, date="2026-11-07")
    await sick(hass, False, date="2026-11-07")
    await _seed_store(setup, 6000)

    assert (await call(hass, "status"))["tdee"] == pytest.approx((20 * 2000 + 6000) / 21, abs=1)


# --- status ----------------------------------------------------------------------------------------------------------


async def test_a_sick_day_in_the_status(hass: HomeAssistant) -> None:
    await call(hass, "log", food="feast", kcal=3000, color="yellow", when="2026-11-28T08:00:00")
    assert (await call(hass, "status"))["range_deviation"] == 1000  # a normal day, for comparison

    await sick(hass)
    status = await call(hass, "status")
    assert status["sick_day"] is True
    assert status["range_position"] == "sick"
    assert status["range_deviation"] == 0
    assert status["suggestions"] == []
    assert status["activity_hint"] is None
    assert status["speech"] == SICK_SPEECH


async def test_sick_wins_over_fasting(hass: HomeAssistant, setup, freezer) -> None:
    configure(hass, setup)
    freezer.move_to("2026-12-06 12:00:00+01:00")
    await sick(hass)
    status = await call(hass, "status")
    assert (status["fast_day"], status["sick_day"], status["range_position"]) == (True, True, "sick")
    assert status["speech"] == SICK_SPEECH


async def test_the_range_position_sensor_accepts_sick(hass: HomeAssistant) -> None:
    assert "sick" in state(hass, "sensor.food_intake_range_position").attributes["options"]
    await sick(hass)
    assert state(hass, "sensor.food_intake_range_position").state == "sick"
    assert state(hass, "sensor.food_intake_range_deviation").state == "0"


async def test_a_sick_day_changes_neither_budget_nor_range(hass: HomeAssistant) -> None:
    before = await call(hass, "status")
    await sick(hass)
    after = await call(hass, "status")
    for key in ("budget", "base_budget", "range_low", "range_high", "remaining", "eaten"):
        assert after[key] == before[key], key


async def test_list_entries_marks_sick_days(hass: HomeAssistant) -> None:
    await sick(hass, date="2026-11-27")
    resp = await call(hass, "list_entries", start="2026-11-27", end="2026-11-28")
    assert resp["days"] == {
        "2026-11-27": {"logged": True, "kcal": 0, "water_ml": 0, "fast": False, "sick": True},
        "2026-11-28": {"logged": True, "kcal": 0, "water_ml": 0, "fast": False, "sick": False},
    }


# --- no nudges -------------------------------------------------------------------------------------------------------


async def test_no_evening_snack_on_a_sick_day(hass: HomeAssistant, ai: FakeAI, lists: Lists, freezer) -> None:
    lists.items["todo.vorrat"] = [{"summary": "Edamame", "description": "500 g", "status": "needs_action", "uid": "1"}]
    await call(hass, "log", food="lunch", kcal=920, color="yellow", when=local(2026, 11, 28, 12, 0).isoformat())
    freezer.move_to("2026-11-28 20:00:00+01:00")
    ai.queue({"items": "250 g edamame", "total_kcal": 620, "total_protein_g": 38})
    assert "snack_idea" in await call(hass, "status")  # the same day without the flag gets one
    ai.tasks.clear()  # the idea is cached now: the flag must hide it as well

    await sick(hass)
    status = await call(hass, "status")
    resp = await call(hass, "log", food="soup", kcal=100, color="green", when=local(2026, 11, 28, 18, 0).isoformat())

    assert ai.tasks == []
    assert "snack_idea" not in status and "snack_idea" not in resp["today"]
    assert status["speech"] == SICK_SPEECH
    assert resp["speech"] == "Logged: soup, 100 kilocalories."


async def test_no_meal_ideas_on_a_sick_day(hass: HomeAssistant, ai: FakeAI, lists: Lists) -> None:
    lists.items["todo.vorrat"] = [{"summary": "Skyr", "description": "500 g", "status": "needs_action", "uid": "1"}]
    ai.queue({"idea1": "Skyr bowl|stock|200 g skyr; 40 g oats|450|35|yellow|"})
    assert "meal_ideas" in await call(hass, "status")  # a normal day at noon gets an idea
    ai.tasks.clear()

    await sick(hass)
    status = await call(hass, "status")
    assert "meal_ideas" not in status
    assert ai.tasks == []
    assert status["speech"] == SICK_SPEECH


async def test_no_activity_hint_on_a_sick_day(hass: HomeAssistant, weights: list) -> None:
    weights.append((local(2026, 11, 28, 7), 86.0))
    await sick(hass)
    resp = await call(hass, "log", food="dinner", kcal=2100, color="yellow")
    assert resp["activity_hint"] is None
    assert resp["today"]["activity_hint"] is None
    assert "walk" not in resp["speech"] and "bike" not in resp["speech"]


async def test_the_drink_reminder_stays_on_a_sick_day(hass: HomeAssistant) -> None:
    await sick(hass)
    resp = await call(hass, "log", food="toast", kcal=100, color="yellow")
    assert resp["nudge"].startswith("Nothing to drink logged today yet.")
    assert resp["speech"] == f"Logged: toast, 100 kilocalories. {resp['nudge']}"


# --- log speech ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("color", "kcal"), [("green", 100), ("yellow", 400), ("orange", 1500)])
async def test_log_speech_has_no_range_colour_or_swap_line(hass: HomeAssistant, color: str, kcal: int) -> None:
    await sick(hass)
    when = local(2026, 11, 28, 9, 0).isoformat()  # more than an hour back: no drink reminder
    resp = await call(hass, "log", food="fries", kcal=kcal, color=color, when=when)
    assert resp["nudge"] is None
    assert resp["speech"] == f"Logged: fries, {kcal:,} kilocalories."


async def test_log_speech_keeps_the_water_lines(hass: HomeAssistant) -> None:
    await sick(hass)
    when = local(2026, 11, 28, 9, 0).isoformat()
    soup = await call(hass, "log", food="soup", kcal=200, color="green", water_ml=300, when=when)
    assert soup["speech"] == "Logged: soup, 200 kilocalories. 0.3 litres of water today."
    tea = await call(hass, "log", food="tea", kcal=0, color="green", water_ml=250, amount=250, unit="ml", when=when)
    assert tea["speech"].startswith("Logged: tea, 250 millilitres. 0.6 litres of water today")


# --- context ---------------------------------------------------------------------------------------------------------


async def test_the_context_text_says_it_is_a_sick_day(hass: HomeAssistant) -> None:
    text = state(hass, "sensor.food_intake_context").attributes["text"]
    assert "sick day" not in text and "Room left in the range" in text

    await sick(hass)
    text = state(hass, "sensor.food_intake_context").attributes["text"]
    assert "Today is a sick day." in text
    assert "Room left in the range" not in text


# --- daily log and CSV -----------------------------------------------------------------------------------------------


def test_the_daily_csv_has_a_sick_column() -> None:
    assert daily_log.DAY_FIELDS[-1] == "sick"
    lines = daily_log.daily_csv([{"date": "2026-11-28", "sick": True}, {"date": "2026-11-27", "sick": False}]).splitlines()
    column = lines[0].split(",").index("sick")
    assert [line.split(",")[column] for line in lines[1:]] == ["true", "false"]


async def test_the_live_row_has_the_flag(hass: HomeAssistant) -> None:
    assert (await summary(hass, "2026-11-28", "2026-11-28"))["2026-11-28"]["sick"] is False
    await sick(hass)
    row = (await summary(hass, "2026-11-28", "2026-11-28"))["2026-11-28"]
    assert row["sick"] is True and row["final"] is False


async def test_the_rollover_row_has_the_flag_and_the_position(hass: HomeAssistant, freezer) -> None:
    await _day_28(hass)
    await sick(hass)
    await rollover(hass, freezer)
    row = (await summary(hass, "2026-11-28", "2026-11-28"))["2026-11-28"]
    assert (row["sick"], row["range_position"], row["final"]) == (True, "sick", True)


async def test_changing_the_flag_of_a_past_day_updates_its_row(hass: HomeAssistant, freezer) -> None:
    await _day_28(hass)
    await rollover(hass, freezer)
    assert (await summary(hass, "2026-11-28", "2026-11-28"))["2026-11-28"]["sick"] is False

    await sick(hass, date="2026-11-28")
    row = (await summary(hass, "2026-11-28", "2026-11-28"))["2026-11-28"]
    assert row["sick"] is True
    assert (row["eaten"], row["budget"], row["range_position"]) == (1000, 1900, "below")  # budget values stay

    await sick(hass, False, date="2026-11-28")
    assert (await summary(hass, "2026-11-28", "2026-11-28"))["2026-11-28"]["sick"] is False
