"""Tests for food_intake.log."""

from __future__ import annotations

from typing import Any

import probatio
import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from .conftest import FakeAI, call

pytestmark = pytest.mark.usefixtures("setup")


async def test_log_with_kcal_and_color_needs_no_ai(hass: HomeAssistant, ai: FakeAI) -> None:
    resp = await call(hass, "log", food="lentil curry", kcal=520, color="green")

    assert ai.tasks == []
    entry = resp["entry"]
    assert entry["food"] == "lentil curry"
    assert entry["kcal"] == 520
    assert entry["color"] == "green"
    assert entry["amount"] == 1.0
    assert entry["unit"] == "portion"
    assert entry["source"] == "manual"
    assert entry["confidence"] is None
    assert entry["photos"] == []
    assert resp["speech"] == "Logged: lentil curry, 520 kcal. You have 1380 kcal left today."
    assert resp["today"]["eaten"] == 520
    assert resp["today"]["remaining"] == 1380


async def test_log_keeps_given_fields(hass: HomeAssistant) -> None:
    resp = await call(
        hass, "log", food="soup", amount=2, unit="bowl", kcal=300, color="yellow",
        source="voice", note="at work", when="2026-11-28T08:15:00",
    )
    entry = resp["entry"]
    assert (entry["amount"], entry["unit"], entry["source"], entry["note"]) == (2.0, "bowl", "voice", "at work")
    assert entry["ts"].startswith("2026-11-28T08:15:00+01:00")


async def test_log_without_color_asks_ai_for_color_only(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({"color": "orange"})
    resp = await call(hass, "log", food="chocolate", kcal=250)

    assert resp["entry"]["color"] == "orange"
    assert resp["entry"]["kcal"] == 250
    assert len(ai.tasks) == 1
    assert ai.fields(ai.tasks[0]) == {"color"}
    assert "chocolate" in ai.tasks[0].instructions


async def test_log_without_kcal_and_no_recipe_asks_ai_to_estimate(
    hass: HomeAssistant, ai: FakeAI
) -> None:
    ai.queue({"kcal": 700, "color": "yellow", "confidence": "low"})
    resp = await call(hass, "log", food="pasta carbonara", amount=2, unit="bowl")

    entry = resp["entry"]
    assert (entry["kcal"], entry["color"], entry["confidence"], entry["recipe_id"]) == (700, "yellow", "low", None)
    assert ai.fields(ai.tasks[0]) == {"kcal", "color", "confidence"}
    assert "2 bowl pasta carbonara" in ai.tasks[0].instructions


async def test_given_color_wins_over_estimated_color(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({"kcal": 700, "color": "yellow", "confidence": "low"})
    resp = await call(hass, "log", food="pasta carbonara", color="orange")
    assert resp["entry"]["color"] == "orange"


async def test_estimate_gets_similar_past_entries_as_calibration(hass: HomeAssistant, ai: FakeAI) -> None:
    await call(hass, "log", food="Pasta carbonara", amount=1, unit="plate", kcal=810, color="yellow",
               when="2026-11-27T19:00:00")
    await call(hass, "log", food="apple", kcal=80, color="green", when="2026-11-27T15:00:00")
    ai.queue({"kcal": 700, "color": "yellow", "confidence": "medium"})

    await call(hass, "log", food="pasta carbonara", unit="bowl")

    instructions = ai.tasks[0].instructions
    assert "Pasta carbonara: 1 plate, 810 kcal" in instructions
    assert "apple" not in instructions


async def test_recipe_match_estimates_serving_once_then_portion(
    hass: HomeAssistant, ai: FakeAI, hass_storage: dict, aioclient_mock: AiohttpClientMocker
) -> None:
    ai.queue(
        {"kcal_per_serving": 450, "color": "yellow"},
        {"kcal": 520, "confidence": "medium"},
    )
    resp = await call(hass, "log", food="lentil curry", amount=1, unit="plate")

    serving_task, portion_task = ai.tasks
    assert ai.fields(serving_task) == {"kcal_per_serving", "color"}
    assert "red lentils" in serving_task.instructions and "coconut milk" in serving_task.instructions
    assert "4 servings" in serving_task.instructions
    assert ai.fields(portion_task) == {"kcal", "confidence"}
    assert "1 plate" in portion_task.instructions and "450 kcal" in portion_task.instructions

    entry = resp["entry"]
    assert (entry["kcal"], entry["color"], entry["recipe_id"], entry["confidence"]) == (520, "yellow", "r1", "medium")
    cached = hass_storage["food_intake"]["data"]["recipes"]["r1"]
    assert (cached["title"], cached["kcal_per_serving"], cached["color"]) == ("Lentil Curry", 450, "yellow")

    ai.queue({"kcal": 300, "confidence": "high"})
    again = await call(hass, "log", food="Lentil curry", amount=0.5, unit="plate")
    assert len(ai.tasks) == 3
    assert again["entry"]["kcal"] == 300 and again["entry"]["color"] == "yellow"
    assert aioclient_mock.call_count == 1


async def test_recipe_portion_estimate_gets_past_entries_of_that_recipe(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({"kcal_per_serving": 450, "color": "green"}, {"kcal": 520, "confidence": "medium"})
    await call(hass, "log", food="lentil curry", unit="plate", when="2026-11-27T19:00:00")
    ai.queue({"kcal": 260, "confidence": "high"})

    await call(hass, "log", food="lentil curry", amount=0.5, unit="plate")

    assert "1 plate: 520 kcal" in ai.tasks[-1].instructions


async def test_without_token_recipes_are_skipped(
    hass: HomeAssistant, ai: FakeAI, entry: Any, aioclient_mock: AiohttpClientMocker
) -> None:
    hass.config_entries.async_update_entry(entry, data={**entry.data, "preperoni_token": ""})
    await hass.config_entries.async_reload(entry.entry_id)
    ai.queue({"kcal": 500, "color": "green", "confidence": "low"})

    resp = await call(hass, "log", food="lentil curry")

    assert aioclient_mock.call_count == 0
    assert resp["entry"]["recipe_id"] is None
    assert ai.fields(ai.tasks[0]) == {"kcal", "color", "confidence"}


async def test_recipe_list_is_loaded_at_most_once_per_hour(
    hass: HomeAssistant, ai: FakeAI, aioclient_mock: AiohttpClientMocker
) -> None:
    ai.queue(*[{"kcal": 100, "color": "green", "confidence": "low"}] * 2)
    await call(hass, "log", food="apple")
    await call(hass, "log", food="pear")
    assert aioclient_mock.call_count == 1


async def test_late_entry_counts_for_the_evening_before(hass: HomeAssistant) -> None:
    await call(hass, "log", food="toast", kcal=200, color="yellow", when="2026-11-28T01:30:00")

    today = await call(hass, "status")
    evening_before = await call(hass, "status", date="2026-11-27")
    assert today["eaten"] == 0
    assert evening_before["eaten"] == 200


async def test_ai_failure_stores_nothing(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue(HomeAssistantError("model unavailable"))
    with pytest.raises(HomeAssistantError):
        await call(hass, "log", food="mystery stew")
    assert (await call(hass, "status"))["entries"] == []


async def test_ai_answer_without_kcal_is_an_error(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({"color": "green"})
    with pytest.raises(HomeAssistantError, match="kcal"):
        await call(hass, "log", food="mystery stew")
    assert (await call(hass, "status"))["entries"] == []


@pytest.mark.parametrize(
    "data",
    [
        {"food": "x", "color": "purple"},
        {"food": "x", "source": "telepathy"},
        {"food": "x", "kcal": -5},
        {"kcal": 100},
    ],
)
async def test_invalid_input_is_rejected(hass: HomeAssistant, data: dict[str, Any]) -> None:
    with pytest.raises(probatio.Invalid):
        await call(hass, "log", **data)
