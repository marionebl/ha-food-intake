"""Standard meals: fixed sets of foods logged in one step, learned values, agent text."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from homeassistant.util import dt as dt_util

from custom_components.food_intake import standard_meals
from custom_components.food_intake.storage import make_entry

from .conftest import FakeAI, call

pytestmark = pytest.mark.usefixtures("setup", "media_dir")

ITEMS = [
    {"food": "oat flakes", "amount": 60, "unit": "g"},
    {"food": "skyr", "amount": 200, "unit": "g"},
]
OATS = {"kcal": 220, "color": "green", "confidence": "high", "lighter_swap": "", "water_ml": 0, "unit": "g", "food_key": "oat flakes", "eating_out": False}
SKYR = {"kcal": 130, "color": "green", "confidence": "high", "lighter_swap": "", "water_ml": 0, "unit": "g", "food_key": "skyr", "eating_out": False}


async def save(hass: HomeAssistant, **kw: Any) -> dict[str, Any]:
    data: dict[str, Any] = {"name": "Usual breakfast", "aliases": ["breakfast", "my breakfast"], "items": ITEMS}
    data.update(kw)
    return (await call(hass, "save_meal", **data))["meal"]  # type: ignore[index]


def test_find_by_key_name_alias_and_plural() -> None:
    meals = {"usual breakfast": {"name": "Usual breakfast", "aliases": ["breakfasts"], "items": []}}
    assert standard_meals.find("usual breakfast", meals) == "usual breakfast"
    assert standard_meals.find("Usual Breakfasts", meals) == "usual breakfast"
    assert standard_meals.find("lunch", meals) is None


async def test_save_and_list(hass: HomeAssistant) -> None:
    meal = await save(hass)
    assert meal["key"] == "usual breakfast"
    assert meal["kcal"] is None
    listed = (await call(hass, "list_meals"))["meals"]  # type: ignore[index]
    assert [m["key"] for m in listed] == ["usual breakfast"]
    assert listed[0]["items"][1] == {"food": "skyr", "amount": 200.0, "unit": "g"}


async def test_save_without_items_needs_an_existing_meal(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError):
        await call(hass, "save_meal", name="Ghost")
    await save(hass)
    renamed = (await call(hass, "save_meal", name="Usual breakfast", aliases=["morning"]))["meal"]  # type: ignore[index]
    assert renamed["items"][0]["food"] == "oat flakes" and renamed["aliases"] == ["morning"]


async def test_first_log_estimates_and_learns_then_second_log_needs_no_ai(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass)
    ai.queue(OATS, SKYR)
    first = await call(hass, "log_meal", meal="my breakfast", source="shortcut")
    assert first["kcal"] == 350  # type: ignore[index]
    assert [e["food"] for e in first["entries"]] == ["oat flakes", "skyr"]  # type: ignore[index]
    assert len({e["note"] for e in first["entries"]}) == 1  # type: ignore[index]
    assert first["speech"].startswith("Logged Usual breakfast: 2 foods, 350 kilocalories.")  # type: ignore[index]
    assert len(ai.tasks) == 2

    second = await call(hass, "log_meal", meal="usual breakfast")
    assert len(ai.tasks) == 2  # learned values: no new AI task
    assert second["kcal"] == 350  # type: ignore[index]
    assert second["today"]["eaten"] == 700  # type: ignore[index]
    learned = (await call(hass, "list_meals"))["meals"][0]  # type: ignore[index]
    assert learned["kcal"] == 350


async def test_scale_and_water(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass, items=[{"food": "coffee", "amount": 1, "unit": "cup", "kcal": 10, "water_ml": 200, "color": "green"}])
    resp = await call(hass, "log_meal", meal="breakfast", scale=2)
    assert resp["kcal"] == 20 and resp["water_ml"] == 400  # type: ignore[index]
    assert resp["entries"][0]["amount"] == 2  # type: ignore[index]
    assert ai.tasks == []


async def test_unknown_meal_and_delete(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError):
        await call(hass, "log_meal", meal="brunch")
    await save(hass)
    assert (await call(hass, "delete_meal", meal="breakfast"))["deleted"] == "usual breakfast"  # type: ignore[index]
    assert (await call(hass, "list_meals"))["meals"] == []  # type: ignore[index]


async def test_agent_context_lists_standard_meals(hass: HomeAssistant) -> None:
    await save(hass)
    text = hass.states.get("sensor.food_intake_context").attributes["text"]  # type: ignore[union-attr]
    assert "Standard meals" in text and "60 g oat flakes" in text


# --- suggestions -----------------------------------------------------------------------------------


async def seed_breakfasts(setup: Any, days: list[int], foods: tuple[str, ...] = ("oat flakes", "skyr")) -> None:
    store = setup.runtime_data.manager.store
    for day in days:
        for n, food in enumerate(foods):
            ts = dt_util.now().replace(hour=8, minute=n * 5, second=0, microsecond=0) - timedelta(days=day)
            await store.async_add_entry(make_entry(food=food, kcal=100, color="green", source="manual", ts=ts))


async def test_frequent_set_is_suggested_in_list_and_agent_text(hass: HomeAssistant, setup: Any) -> None:
    await seed_breakfasts(setup, [1, 2, 3])
    suggestions = (await call(hass, "list_meals"))["suggestions"]  # type: ignore[index]
    assert [i["food"] for i in suggestions[0]["items"]] == ["oat flakes", "skyr"] and suggestions[0]["days"] == 3
    await setup.runtime_data.manager._changed()
    text = hass.states.get("sensor.food_intake_context").attributes["text"]  # type: ignore[union-attr]
    assert "offer once to save it as a standard meal" in text


async def test_two_days_or_a_saved_meal_gives_no_suggestion(hass: HomeAssistant, setup: Any) -> None:
    await seed_breakfasts(setup, [1, 2])
    assert (await call(hass, "list_meals"))["suggestions"] == []  # type: ignore[index]
    await seed_breakfasts(setup, [3])
    assert len((await call(hass, "list_meals"))["suggestions"]) == 1  # type: ignore[index]
    await save(hass)
    assert (await call(hass, "list_meals"))["suggestions"] == []  # type: ignore[index]


async def test_logged_standard_meals_are_not_suggested(hass: HomeAssistant, setup: Any) -> None:
    await seed_breakfasts(setup, [1, 2, 3, 4])
    store = setup.runtime_data.manager.store
    for entry in store.entries:
        entry["note"] = "standard meal: Usual breakfast"
    assert (await call(hass, "list_meals"))["suggestions"] == []  # type: ignore[index]


# --- photos ----------------------------------------------------------------------------------------

LEARNED = [
    {"food": "oat flakes", "amount": 60, "unit": "g", "kcal": 220, "color": "green"},
    {"food": "skyr", "amount": 200, "unit": "g", "kcal": 130, "color": "green"},
]


def photo_answer(confidence: str) -> dict[str, Any]:
    return {
        "food": "oats and skyr", "fraction_eaten": 1.0, "kcal_eaten": 400, "color": "green",
        "confidence": confidence, "recipe_match_hint": "", "water_ml": 0, "unit": "plate",
        "scale": "", "vessel": "", "food_key": "meal:usual breakfast|oats in a bowl, skyr in a cup",
    }


async def _photo(hass_client: Any, ai: FakeAI, confidence: str, **fields: str) -> dict[str, Any]:
    from .test_http import URL, form

    ai.queue(photo_answer(confidence))
    resp = await (await hass_client()).post(URL, data=form(photo=(b"\xff\xd8photo", "image/jpeg"), **fields))
    assert resp.status == 200
    return await resp.json()


async def test_a_sure_photo_of_a_standard_meal_logs_all_items(hass: HomeAssistant, hass_client: Any, ai: FakeAI) -> None:
    await save(hass, items=LEARNED)
    body = await _photo(hass_client, ai, "high", confirm="false", auto="true")
    assert "Standard meals" in ai.tasks[0].instructions and "meal:<key>" in ai.tasks[0].instructions
    assert body["status"] == "logged" and body["meal"] == "usual breakfast" and body["kcal"] == 350
    assert len((await call(hass, "list_entries"))["entries"]) == 2  # type: ignore[arg-type]


async def test_an_unsure_photo_asks_then_confirm_logs_the_meal(hass: HomeAssistant, hass_client: Any, ai: FakeAI) -> None:
    await save(hass, items=LEARNED)
    body = await _photo(hass_client, ai, "medium", confirm="false", auto="true")
    assert body["status"] == "confirm" and body["pending"]["food"] == "Usual breakfast"
    assert body["speech"].endswith("Shall I log it?")
    assert (await call(hass, "list_entries"))["entries"] == []  # type: ignore[index]
    done = await call(hass, "confirm_pending")
    assert done["kcal"] == 350 and len(done["entries"]) == 2  # type: ignore[index]
    assert (await call(hass, "status"))["pending"] == []  # type: ignore[index]


# --- button ----------------------------------------------------------------------------------------


async def test_each_meal_gets_a_button_that_logs_it(hass: HomeAssistant) -> None:
    await save(hass, items=LEARNED)
    await hass.async_block_till_done()
    state = hass.states.get("button.food_intake_log_usual_breakfast")
    assert state is not None and state.attributes["items"] == ["oat flakes", "skyr"]
    await hass.services.async_call("button", "press", {"entity_id": state.entity_id}, blocking=True)
    entries = (await call(hass, "list_entries"))["entries"]  # type: ignore[index]
    assert [e["source"] for e in entries] == ["dashboard", "dashboard"]
    await call(hass, "delete_meal", meal="usual breakfast")
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id) is None  # the button of a deleted meal is removed


async def test_rename_keeps_key_and_old_name_as_alias(hass: HomeAssistant) -> None:
    await save(hass, items=LEARNED)
    await hass.async_block_till_done()
    meal = (await call(hass, "rename_meal", meal="breakfast", new_name="Weekday breakfast"))["meal"]  # type: ignore[index]
    assert meal["key"] == "usual breakfast" and meal["name"] == "Weekday breakfast"
    assert "Usual breakfast" in meal["aliases"]
    await call(hass, "save_meal", name="Lunch", items=LEARNED)
    with pytest.raises(ServiceValidationError):
        await call(hass, "rename_meal", meal="lunch", new_name="weekday breakfast")
    await hass.async_block_till_done()
    assert hass.states.get("button.food_intake_log_usual_breakfast").attributes["friendly_name"] == "Food Intake Log Weekday breakfast"  # type: ignore[union-attr]
