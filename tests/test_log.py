"""Tests for food_intake.log."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import probatio
import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.food_intake import feedback

from .conftest import FakeAI, FakePreperoni, call, local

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
    assert resp["speech"].startswith("Logged: lentil curry, 520 kilocalories. 1,380 kilocalories left today. ")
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
    assert ai.fields(ai.tasks[0]) == {"kcal", "color", "confidence", "lighter_swap", "water_ml", "unit", "food_key", "eating_out"}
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
    assert "- apple" not in instructions


async def test_recipe_match_estimates_the_serving_once_and_computes_every_portion(
    hass: HomeAssistant, ai: FakeAI, hass_storage: dict, preperoni: FakePreperoni
) -> None:
    ai.queue({"kcal_per_serving": 450, "protein_g": 22, "carbs_g": 50, "fat_g": 15, "color": "yellow"})
    resp = await call(hass, "log", food="lentil curry", amount=1, unit="plate")

    assert len(ai.tasks) == 1
    serving_task = ai.tasks[0]
    assert ai.fields(serving_task) == {"kcal_per_serving", "protein_g", "carbs_g", "fat_g", "color"}
    assert "red lentils" in serving_task.instructions and "coconut milk" in serving_task.instructions
    assert "4 servings" in serving_task.instructions

    entry = resp["entry"]
    assert (entry["kcal"], entry["color"], entry["recipe_id"], entry["confidence"]) == (450, "yellow", "r1", "medium")
    cached = hass_storage["food_intake"]["data"]["recipes"]["r1"]
    assert (cached["title"], cached["kcal_per_serving"], cached["color"], cached["protein_g"]) == ("Lentil Curry", 450, "yellow", 22)

    again = await call(hass, "log", food="Lentil curry", amount=0.5, unit="plate")
    assert len(ai.tasks) == 1
    assert again["entry"]["kcal"] == 225 and again["entry"]["color"] == "yellow"
    assert len(preperoni.get_calls) == 1  # the nutrition cache spares the second lookup


async def test_recipe_portion_estimate_gets_past_entries_of_that_recipe(
    hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni
) -> None:
    ai.queue({"kcal_per_serving": 450, "color": "green"}, {"kcal": 520, "confidence": "medium"})
    await call(hass, "log", food="lentil curry", unit="slice", when="2026-11-27T19:00:00")
    ai.queue({"kcal": 260, "confidence": "high"})

    await call(hass, "log", food="lentil curry", amount=0.5, unit="slice")

    assert "1 slice: 520 kcal" in ai.tasks[-1].instructions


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


SWAP_ESTIMATE = {"kcal": 700, "color": "orange", "confidence": "low", "lighter_swap": "oven-baked wedges"}


async def _history(hass: HomeAssistant, food: str, kcal: int, color: str, days: range) -> None:
    for n in days:
        day = (local(2026, 11, 28) - timedelta(days=n)).date().isoformat()
        await call(hass, "log", food=food, kcal=kcal, color=color, when=f"{day}T12:10:00")


async def test_green_entry_speech_has_a_stable_encouraging_line(hass: HomeAssistant) -> None:
    resp = await call(hass, "log", food="salad", kcal=200, color="green")
    speech = resp["speech"].removesuffix(" " + resp["nudge"])
    line = speech.removeprefix("Logged: salad, 200 kilocalories. 1,700 kilocalories left today. ")
    assert line in [feedback.TEMPLATES[key] for key in feedback.GREEN_KEYS]
    assert line == feedback.TEMPLATES[feedback.green_key(resp["entry"]["id"])]


async def test_orange_entry_uses_a_green_food_from_his_own_history(hass: HomeAssistant, ai: FakeAI) -> None:
    await _history(hass, "lentil soup", 320, "green", range(1, 4))
    resp = await call(hass, "log", food="fries", kcal=700, color="orange")

    assert ai.tasks == []
    assert resp["speech"].removesuffix(" " + resp["nudge"]).endswith(
        " Next time, lentil soup (about 320 kilocalories) is a lighter swap you already like."
    )


async def test_orange_entry_without_history_uses_the_ai_swap(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue(dict(SWAP_ESTIMATE))
    resp = await call(hass, "log", food="fries")

    assert len(ai.tasks) == 1
    assert "lighter_swap" in ai.fields(ai.tasks[0])
    assert "lighter" in ai.tasks[0].instructions
    assert resp["speech"].removesuffix(" " + resp["nudge"]).endswith(" A lighter swap next time: oven-baked wedges.")


async def test_habit_swap_wins_over_the_ai_swap(hass: HomeAssistant, ai: FakeAI) -> None:
    await _history(hass, "lentil soup", 320, "green", range(1, 4))
    ai.queue(dict(SWAP_ESTIMATE))
    resp = await call(hass, "log", food="fries")

    assert "lentil soup" in resp["speech"]
    assert "oven-baked wedges" not in resp["speech"]


async def test_explicit_kcal_and_color_without_history_has_no_swap_and_no_ai_call(
    hass: HomeAssistant, ai: FakeAI
) -> None:
    resp = await call(hass, "log", food="fries", kcal=700, color="orange")

    assert ai.tasks == []
    assert "swap" not in resp["speech"]


async def test_ai_swap_is_ignored_for_green_and_yellow(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({"kcal": 300, "color": "yellow", "confidence": "low", "lighter_swap": "something"})
    resp = await call(hass, "log", food="pasta")
    assert "swap" not in resp["speech"]


async def test_orange_heavy_day_says_the_swap_not_the_generic_hint(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue(dict(SWAP_ESTIMATE))
    resp = await call(hass, "log", food="fries")
    assert "lighter swap" in resp["speech"]
    assert "green-heavy" not in resp["speech"]


async def test_the_dashboard_is_a_source_of_log(hass: HomeAssistant) -> None:
    resp = await call(hass, "log", food="apple", kcal=80, color="green", source="dashboard")
    assert resp["entry"]["source"] == "dashboard"  # type: ignore[index]
    with pytest.raises(Exception):  # noqa: B017
        await call(hass, "log", food="apple", kcal=80, color="green", source="bogus")
