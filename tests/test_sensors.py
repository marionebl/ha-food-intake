"""Tests for the sensors."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from .conftest import ACTIVE_ENTITY, call, local

pytestmark = pytest.mark.usefixtures("setup")

IDS = [
    "eaten_today", "budget", "base_budget", "activity_bonus", "remaining", "green_today", "yellow_today", "orange_today",
    "tdee", "trend_weight", "to_target", "target_date", "intake_7d_avg", "last_entry", "range_low", "range_high", "range_position", "range_deviation", "water_today", "context", "todays_meal",
    "protein_today", "carbs_today", "fat_today", "protein_share", "carbs_share", "fat_share",
]


def state(hass: HomeAssistant, key: str):
    return hass.states.get(f"sensor.food_intake_{key}")


async def test_all_sensors_exist_on_one_device(setup, hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    entries = er.async_entries_for_config_entry(registry, setup.entry_id)
    assert {e.entity_id for e in entries} == {f"sensor.food_intake_{k}" for k in IDS} | {"switch.food_intake_sick_today"}
    devices = {e.device_id for e in entries}
    assert len(devices) == 1
    assert dr.async_get(hass).async_get(devices.pop()).name == "Food Intake"


async def test_initial_values(hass: HomeAssistant) -> None:
    assert state(hass, "eaten_today").state == "0"
    assert state(hass, "budget").state == "1900"
    assert state(hass, "base_budget").state == "1900"
    assert state(hass, "activity_bonus").state == "0"
    assert state(hass, "remaining").state == "1900"
    assert state(hass, "tdee").state == "unknown"
    assert state(hass, "tdee").attributes["source"] == "start"
    assert state(hass, "tdee").attributes["days_used"] == 0
    assert state(hass, "trend_weight").state == "unknown"
    assert state(hass, "to_target").state == "unknown"
    assert state(hass, "target_date").state == "unknown"
    assert state(hass, "intake_7d_avg").state == "unknown"
    assert state(hass, "last_entry").state == "unknown"


async def test_units_and_classes(hass: HomeAssistant) -> None:
    eaten = state(hass, "eaten_today")
    assert eaten.attributes["unit_of_measurement"] == "kcal"
    assert eaten.attributes["state_class"] == "total"
    assert eaten.attributes["last_reset"].startswith("2026-11-28T03:00:00")  # 04:00 Berlin
    assert state(hass, "budget").attributes["unit_of_measurement"] == "kcal"
    assert state(hass, "trend_weight").attributes["unit_of_measurement"] == "kg"


async def test_sensors_follow_each_log(hass: HomeAssistant) -> None:
    await call(hass, "log", food="salad", kcal=300, color="green")
    await call(hass, "log", food="pasta", kcal=600, color="yellow")
    await call(hass, "log", food="fries", kcal=500, color="orange")

    assert state(hass, "eaten_today").state == "1400"
    assert state(hass, "remaining").state == "500"
    assert state(hass, "green_today").state == "300"
    assert state(hass, "yellow_today").state == "600"
    assert state(hass, "orange_today").state == "500"
    attrs = state(hass, "eaten_today").attributes
    assert [(e["food"], e["kcal"], e["color"]) for e in attrs["entries"]] == [
        ("salad", 300, "green"), ("pasta", 600, "yellow"), ("fries", 500, "orange"),
    ]
    assert set(attrs["entries"][0]) == {"id", "time", "food", "kcal", "color"}
    last = state(hass, "last_entry")
    assert last.state == "fries"
    assert last.attributes["entry"]["kcal"] == 500


async def test_remaining_goes_negative(hass: HomeAssistant) -> None:
    await call(hass, "log", food="feast", kcal=3000, color="yellow")
    assert state(hass, "remaining").state == "-1100"


async def test_sensors_follow_update_and_delete(hass: HomeAssistant) -> None:
    entry = (await call(hass, "log", food="soup", kcal=300, color="green"))["entry"]
    await call(hass, "update_entry", entry_id=entry["id"], kcal=400)
    assert state(hass, "eaten_today").state == "400"
    await call(hass, "delete_entry", entry_id=entry["id"])
    assert state(hass, "eaten_today").state == "0"
    assert state(hass, "last_entry").state == "unknown"


async def test_intake_7d_avg_uses_complete_days_only(hass: HomeAssistant) -> None:
    for days_ago, kcal in ((1, 2000), (2, 2200), (3, 500), (9, 5000)):
        day = (local(2026, 11, 28) - timedelta(days=days_ago)).date().isoformat()
        await call(hass, "log", food="day", kcal=kcal, color="yellow", when=f"{day}T12:00:00")
    await call(hass, "log", food="today", kcal=900, color="yellow")

    assert float(state(hass, "intake_7d_avg").state) == pytest.approx(2100)


async def test_day_boundary_resets_today_sensors(hass: HomeAssistant, freezer) -> None:
    await call(hass, "log", food="soup", kcal=300, color="green")
    assert state(hass, "eaten_today").state == "300"

    freezer.move_to("2026-11-29 04:00:06+01:00")
    async_fire_time_changed(hass, local(2026, 11, 29, 4, 0, 6))
    await hass.async_block_till_done()

    assert state(hass, "eaten_today").state == "0"
    assert state(hass, "green_today").state == "0"
    assert state(hass, "eaten_today").attributes["last_reset"].startswith("2026-11-29T03:00:00")
    assert state(hass, "last_entry").state == "soup"


async def test_sensors_refresh_every_30_minutes(hass: HomeAssistant, weights: list, freezer) -> None:
    assert state(hass, "trend_weight").state == "unknown"
    weights.append((local(2026, 11, 28, 7), 80.0))

    freezer.tick(timedelta(minutes=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert float(state(hass, "trend_weight").state) == pytest.approx(80.0)


async def test_budget_refreshes_when_the_active_energy_entity_changes(hass: HomeAssistant, active: dict) -> None:
    assert state(hass, "activity_bonus").state == "0"

    active[date(2026, 11, 28)] = 440
    hass.states.async_set(ACTIVE_ENTITY, "440")
    await hass.async_block_till_done()

    assert state(hass, "activity_bonus").state == "220"
    assert state(hass, "base_budget").state == "1900"
    assert state(hass, "budget").state == "2120"
    assert state(hass, "remaining").state == "2120"


async def test_other_entities_do_not_trigger_a_refresh(hass: HomeAssistant, active: dict) -> None:
    active[date(2026, 11, 28)] = 440
    hass.states.async_set("sensor.something_else", "440")
    await hass.async_block_till_done()
    assert state(hass, "activity_bonus").state == "0"


async def test_stale_active_energy_gives_no_bonus_sensor_value(hass: HomeAssistant, active: dict) -> None:
    active[date(2026, 11, 27)] = 344
    hass.states.async_set(ACTIVE_ENTITY, "344")
    await hass.async_block_till_done()
    assert state(hass, "activity_bonus").state == "0"


async def test_to_target_and_target_date_follow_the_trend(hass: HomeAssistant, weights: list, freezer) -> None:
    weights.append((local(2026, 11, 28, 7), 85.5))
    freezer.tick(timedelta(minutes=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    to_target = state(hass, "to_target")
    assert to_target.state == "15.5"
    assert to_target.attributes["unit_of_measurement"] == "kg"
    target_date = state(hass, "target_date")
    assert target_date.attributes["device_class"] == "date"
    assert target_date.state == (date(2026, 11, 28) + timedelta(weeks=62)).isoformat()


async def test_target_date_is_unknown_once_the_target_is_reached(hass: HomeAssistant, weights: list, freezer) -> None:
    weights.append((local(2026, 11, 28, 7), 69.0))
    freezer.tick(timedelta(minutes=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert state(hass, "to_target").state == "0.0"
    assert state(hass, "target_date").state == "unknown"


async def test_range_sensors_follow_the_day(hass: HomeAssistant) -> None:
    assert state(hass, "range_low").state == "1650"
    assert state(hass, "range_high").state == "2000"
    assert state(hass, "range_position").state == "below"
    assert state(hass, "budget").state == "1900"
    assert state(hass, "remaining").state == "1900"

    await call(hass, "log", food="a", kcal=1700, color="yellow")
    assert state(hass, "range_position").state == "in"
    assert state(hass, "remaining").state == "200"

    await call(hass, "log", food="b", kcal=400, color="yellow")
    assert state(hass, "range_position").state == "above"


async def test_range_position_is_an_enum_sensor(hass: HomeAssistant) -> None:
    attrs = state(hass, "range_position").attributes
    assert attrs["device_class"] == "enum"
    assert attrs["options"] == ["below", "in", "above", "fasting", "sick"]
    assert state(hass, "range_low").attributes["unit_of_measurement"] == "kcal"
    assert state(hass, "range_high").attributes["unit_of_measurement"] == "kcal"


async def test_range_sensors_follow_the_options(hass: HomeAssistant, setup) -> None:
    hass.config_entries.async_update_entry(setup, options={"range_below": 100, "range_above": 50})
    await call(hass, "log", food="a", kcal=100, color="yellow")
    assert state(hass, "range_low").state == "1800"
    assert state(hass, "range_high").state == "1950"


async def test_activity_bonus_follows_the_live_sequence_of_a_restart(hass: HomeAssistant, freezer, setup) -> None:
    from unittest.mock import patch

    from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

    from custom_components.food_intake.active import async_active_energy

    async def put(when: str, value: str, restart: bool = False) -> None:
        freezer.move_to(when)
        if restart:
            hass.states.async_remove(ACTIVE_ENTITY)
        hass.states.async_set(ACTIVE_ENTITY, value)
        await async_wait_recording_done(hass)
        await hass.async_block_till_done()

    with patch("custom_components.food_intake.manager.async_active_energy", async_active_energy):
        await put("2026-11-28 21:31:00+01:00", "458")
        await put("2026-11-28 23:24:50+01:00", "513")
        await put("2026-11-29 07:52:52+01:00", "513", restart=True)
        assert state(hass, "activity_bonus").state == "0"

        await put("2026-11-29 08:40:03+01:00", "53")
        assert state(hass, "activity_bonus").state == "27"
        assert state(hass, "budget").state == "1927"
