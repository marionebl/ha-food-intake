"""This week's plan, recently cooked recipes and the stock as priors when recognising food."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from homeassistant.core import HomeAssistant

from custom_components.food_intake.storage import make_entry

from .conftest import PLAN, REAL_RECIPE, FakeAI, FakePlan, FakePreperoni, Lists, call, set_today
from .test_protein_plan import seed
from .test_recipe_nutrition import NUTRITION

pytestmark = pytest.mark.usefixtures("setup")

ID = "media-source://media_source/local/food_intake"
PHOTO = {"food": "soup", "fraction_eaten": 1, "kcal_eaten": 400, "color": "green", "confidence": "high", "recipe_match_hint": ""}
TITLES = {
    "r1": "Linsencurry", "r2": "Grießnockerl", "r3": "Apfelkuchen", "r4": "Rote-Linsen-Tomaten-Suppe",
    "r5": "Gemüsepfanne", "r6": "Käsespätzle", "r7": "Nie gekocht", "r9": "Alter Eintopf",
}
LAST = "plans/2026-47"
LABEL = "planned this week or cooked recently: more likely"
STOCK_HEAD = "Items at home (more likely; use the product name when it fits):"


def recipe(rid: str) -> dict[str, Any]:
    return {**REAL_RECIPE, "id": rid, "title": TITLES[rid], "ingredients": [{"name": f"Zutat {rid}", "quantity": 1, "unit": "g", "raw": f"1 g Zutat {rid}"}]}


@pytest.fixture
def week(hass: HomeAssistant, setup: Any, plan: FakePlan, preperoni: FakePreperoni, lists: Lists) -> FakePlan:
    """This week r1 (today), r2 discarded, r3, r4, r6 cooked; last week r5 cooked and r7 not; r9 only eaten."""
    preperoni.recipes = [recipe(rid) for rid in TITLES]
    plan.response = {**PLAN, "data": {
        "weekKey": "2026-48", "recipeIds": ["r1", "r2", "r3", "r4", "r6"],
        "days": {"r1": "sat", "r3": "sun"}, "status": {"r2": "discarded", "r6": "cooked"}, "cookedAt": {},
    }}
    plan.by_path[LAST] = {"exists": True, "rev": 3, "data": {
        "weekKey": "2026-47", "recipeIds": ["r5", "r7"], "days": {}, "status": {"r5": "cooked"}, "cookedAt": {},
    }}
    set_today(hass, "Linsencurry", recipe_id="r1", title="Linsencurry", servings=4)
    lists.items["todo.vorrat"] = [
        {"summary": "Skyr", "description": "500 g", "status": "needs_action", "uid": "1"},
        {"summary": "Feta", "description": "200 g", "status": "needs_action", "uid": "2", "due": "2026-11-27"},
    ]
    return plan


@pytest.fixture
def photos(media_dir: Path) -> Path:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "p.jpg").write_bytes(b"\xff\xd8jpeg")
    return folder


async def eat(setup: Any, recipe_id: str, food: str) -> None:
    await setup.runtime_data.manager.store.async_add_entry(make_entry(food=food, kcal=300, color="green", source="manual", recipe_id=recipe_id))


# --- the text log -----------------------------------------------------------------------------------------------


async def test_a_text_log_links_a_week_recipe_without_searching(hass: HomeAssistant, ai: FakeAI, week: FakePlan, setup: Any, preperoni: FakePreperoni) -> None:
    seed(setup, preperoni, "r4", 20, kcal=400)
    resp = await call(hass, "log", food="Linsen Suppe", unit="plate")
    assert resp["entry"]["recipe_id"] == "r4"  # type: ignore[index]
    assert preperoni.search_calls == [] and ai.tasks == []


async def test_a_cooked_recipe_of_last_week_is_found_too(hass: HomeAssistant, ai: FakeAI, week: FakePlan, setup: Any, preperoni: FakePreperoni) -> None:
    seed(setup, preperoni, "r5", 20, kcal=500)
    resp = await call(hass, "log", food="Gemüse Pfanne", unit="plate")
    assert resp["entry"]["recipe_id"] == "r5" and preperoni.search_calls == []  # type: ignore[index]


async def test_a_food_that_is_no_candidate_still_goes_to_the_global_search(hass: HomeAssistant, ai: FakeAI, week: FakePlan, preperoni: FakePreperoni) -> None:
    ai.queue({"kcal": 300, "color": "yellow", "confidence": "low"})
    await call(hass, "log", food="muesli")
    assert preperoni.search_calls == [{"query": "muesli"}]


async def test_a_discarded_or_unplanned_recipe_is_not_a_candidate(hass: HomeAssistant, ai: FakeAI, week: FakePlan, preperoni: FakePreperoni) -> None:
    ai.queue(dict(NUTRITION))
    await call(hass, "log", food="Grießnockerl")  # discarded: the global search decides
    assert preperoni.search_calls == [{"query": "Grießnockerl"}]


# --- the photo prompt -----------------------------------------------------------------------------------------------


async def test_plan_and_cooked_recipes_come_before_eaten_history(hass: HomeAssistant, ai: FakeAI, week: FakePlan, photos: Path, setup: Any) -> None:
    await eat(setup, "r9", "Alter Eintopf")
    ai.queue(dict(PHOTO))
    await call(hass, "log_photo", before=f"{ID}/p.jpg")
    text = ai.tasks[0].instructions
    assert LABEL in text
    order = [text.index(t) for t in ("Linsencurry", "Apfelkuchen", "Rote-Linsen-Tomaten-Suppe", "Käsespätzle", "Gemüsepfanne", "Alter Eintopf")]
    assert order == sorted(order), order
    assert "Grießnockerl" not in text and "Nie gekocht" not in text


async def test_eaten_history_never_cuts_off_the_plan(hass: HomeAssistant, ai: FakeAI, week: FakePlan, photos: Path, setup: Any) -> None:
    for n in range(40):
        await eat(setup, f"e{n}", f"Eaten {n:02d}")
    ai.queue(dict(PHOTO))
    await call(hass, "log_photo", before=f"{ID}/p.jpg")
    text = ai.tasks[0].instructions
    for title in ("Linsencurry", "Apfelkuchen", "Rote-Linsen-Tomaten-Suppe", "Käsespätzle", "Gemüsepfanne"):
        assert title in text
    assert text.count("Eaten ") == 30  # the history keeps its own cap


async def test_a_photo_hint_matches_the_plan_before_the_search(hass: HomeAssistant, ai: FakeAI, week: FakePlan, photos: Path, setup: Any, preperoni: FakePreperoni) -> None:
    seed(setup, preperoni, "r4", 20, kcal=400)
    ai.queue({**PHOTO, "recipe_match_hint": "Rote-Linsen-Tomaten-Suppe"})
    await call(hass, "log_photo", before=f"{ID}/p.jpg")
    assert preperoni.search_calls == []
    assert (await call(hass, "status"))["pending"][0]["recipe_id"] == "r4"  # type: ignore[index]


# --- the stock -------------------------------------------------------------------------------------------------------


async def test_the_stock_is_in_the_photo_and_the_text_estimate_prompts(hass: HomeAssistant, ai: FakeAI, week: FakePlan, photos: Path) -> None:
    ai.queue(dict(PHOTO), {"kcal": 300, "color": "yellow", "confidence": "low"})
    await call(hass, "log_photo", before=f"{ID}/p.jpg")
    await call(hass, "log", food="muesli")
    for task in ai.tasks:
        assert f"{STOCK_HEAD}\n- Skyr: 500 g" in task.instructions
        assert "Feta" not in task.instructions  # past its due date
    assert ai.fields(ai.tasks[0]) == {
        "food", "kcal_eaten", "fraction_eaten", "color", "confidence", "water_ml", "unit", "food_key", "scale", "vessel", "recipe_match_hint", "lighter_swap",
    }


async def test_no_stock_means_no_stock_block(hass: HomeAssistant, ai: FakeAI, week: FakePlan, lists: Lists) -> None:
    lists.items["todo.vorrat"] = []
    ai.queue({"kcal": 300, "color": "yellow", "confidence": "low"})
    await call(hass, "log", food="muesli")
    assert "Items at home" not in ai.tasks[0].instructions


# --- robustness and cost -----------------------------------------------------------------------------------------------


async def test_a_missing_plan_of_last_week_does_not_fail_the_log(hass: HomeAssistant, ai: FakeAI, week: FakePlan, photos: Path) -> None:
    week.by_path[LAST] = {"exists": False}
    ai.queue(dict(PHOTO))
    await call(hass, "log_photo", before=f"{ID}/p.jpg")
    text = ai.tasks[0].instructions
    assert "Käsespätzle" in text and "Gemüsepfanne" not in text


async def test_without_any_plan_nothing_changes(hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni, photos: Path) -> None:
    ai.queue(dict(PHOTO))
    await call(hass, "log_photo", before=f"{ID}/p.jpg")
    assert LABEL not in ai.tasks[0].instructions


async def test_the_plan_and_the_stock_are_read_once_per_ten_minutes(hass: HomeAssistant, ai: FakeAI, week: FakePlan, lists: Lists, freezer: Any) -> None:
    ai.queue(*[{"kcal": 300, "color": "yellow", "confidence": "low"}] * 3)
    await call(hass, "log", food="muesli")
    await call(hass, "log", food="porridge")
    assert week.calls == ["plans/2026-48", LAST]
    assert [r for r in lists.reads if r[0] == "todo.vorrat"] == [("todo.vorrat", ["needs_action"])]
    freezer.tick(timedelta(minutes=9))
    await call(hass, "log", food="bread")
    assert len(week.calls) == 2
    freezer.tick(timedelta(minutes=2))
    ai.queue({"kcal": 300, "color": "yellow", "confidence": "low"})
    await call(hass, "log", food="toast")
    assert week.calls == ["plans/2026-48", LAST] * 2
    assert len([r for r in lists.reads if r[0] == "todo.vorrat"]) == 2
