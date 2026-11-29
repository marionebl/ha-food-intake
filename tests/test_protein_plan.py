"""food_intake.protein_plan: add-ons for low-protein meals of the week and a shopping draft, without writing lists."""

from __future__ import annotations

from typing import Any

import pytest

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse

from custom_components.food_intake import protein, recipes

from .conftest import PLAN, REAL_RECIPE, FakeAI, FakePlan, FakePreperoni, call

pytestmark = pytest.mark.usefixtures("setup")


class Lists:
    """Fake todo lists; every write is recorded."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.items: dict[str, list[dict[str, Any]]] = {"todo.vorrat": [], "todo.shopping_list": []}
        self.writes: list[str] = []
        self.reads: list[tuple[str, Any]] = []
        hass.services.async_register("todo", "get_items", self._get, supports_response=SupportsResponse.ONLY)
        for name in ("add_item", "update_item", "remove_item", "remove_completed_items"):
            hass.services.async_register("todo", name, self._write(name))

    async def _get(self, call_: ServiceCall) -> dict[str, Any]:
        entity = call_.data["entity_id"]
        self.reads.append((entity, call_.data.get("status")))
        wanted = call_.data.get("status") or ["needs_action", "completed"]
        return {entity: {"items": [i for i in self.items[entity] if i.get("status", "needs_action") in wanted]}}

    def _write(self, name: str):  # noqa: ANN202
        async def handler(call_: ServiceCall) -> None:
            self.writes.append(name)

        return handler


@pytest.fixture
def lists(hass: HomeAssistant) -> Lists:
    return Lists(hass)


def seed(setup: Any, preperoni: FakePreperoni, recipe_id: str, protein_g: float | None, kcal: int = 600) -> None:
    """Cache the nutrition of a recipe as the precompute would."""
    recipe = recipes.parse_recipe({"recipe": next(r for r in preperoni.recipes if r["id"] == recipe_id)})
    store = setup.runtime_data.manager.store
    store._recipes[recipe_id] = {
        "title": recipe["title"], "kcal_per_serving": kcal, "protein_g": protein_g, "carbs_g": 50, "fat_g": 10,
        "color": "green", "ingredients_hash": recipes.ingredients_hash(recipe["ingredients"]), "estimated_at": "2026-11-28T00:00:00+01:00",
    }


@pytest.fixture
def week(plan: FakePlan, preperoni: FakePreperoni, setup: Any) -> FakePlan:
    """Five recipes in the plan, r5 discarded: proteins 10, 18, 24.9, 25 and 5."""
    preperoni.recipes = [
        {**REAL_RECIPE, "id": f"r{n}", "title": f"Meal {n}", "ingredients": [{"name": f"Zutat {n}", "quantity": n, "unit": "g", "raw": f"{n} g Zutat {n}"}]}
        for n in range(1, 6)
    ]
    plan.response = {
        **PLAN,
        "data": {**PLAN["data"], "recipeIds": ["r1", "r2", "r3", "r4", "r5"], "days": {"r1": "sat", "r2": "sun"}, "status": {"r5": "discarded"}},
    }
    for rid, grams in (("r1", 10), ("r2", 18), ("r3", 24.9), ("r4", 25), ("r5", 5)):
        seed(setup, preperoni, rid, grams)
    return plan


# --- the add-ons -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "gap", "amount", "unit", "kcal", "grams"),
    [
        ("eggs", 20, 4, "pcs", 312, 25.2), ("eggs", 5, 2, "pcs", 156, 12.6),
        ("skyr", 20, 200, "g", 126, 22), ("quark", 20, 200, "g", 134, 24), ("skyr", 5, 100, "g", 63, 11),
        ("chicken breast", 20, 100, "g", 110, 23), ("tofu", 20, 200, "g", 240, 25.0), ("cottage cheese", 5, 100, "g", 98, 11),
    ],
)
def test_the_add_on_covers_the_protein_gap(key: str, gap: float, amount: float, unit: str, kcal: int, grams: float) -> None:
    result = protein.add_on(protein.ADDONS[key], gap)
    assert (result["amount"], result["unit"], result["kcal"], result["protein_g"]) == (amount, unit, kcal, grams)


# --- the plan ---------------------------------------------------------------------------------------------------


async def test_meals_below_25_grams_get_one_add_on_each_and_discarded_ones_are_ignored(hass: HomeAssistant, week: FakePlan, lists: Lists, ai: FakeAI) -> None:
    result = await call(hass, "protein_plan")
    low = result["low_protein"]  # type: ignore[index]
    assert [(m["recipe_id"], m["protein_g_per_serving"], m["add_on"]["key"]) for m in low] == [
        ("r1", 10, "eggs"), ("r2", 18, "skyr"), ("r3", 24.9, "quark"),
    ]
    assert low[0]["day"] == "sat" and low[2]["day"] is None and low[0]["title"] == "Meal 1"
    assert (low[0]["add_on"]["amount"], low[0]["add_on"]["unit"], low[0]["add_on"]["kcal"], low[0]["add_on"]["protein_g"]) == (4, "pcs", 312, 25.2)
    assert ai.tasks == []


def test_the_add_ons_rotate_and_the_week_is_totalled_per_add_on() -> None:
    chosen = protein.assign([10.0] * 7)
    assert [c["key"] for c in chosen] == ["eggs", "skyr", "quark", "chicken breast", "tofu", "cottage cheese", "eggs"]
    assert protein.totals(chosen) == {"eggs": 8, "skyr": 200, "quark": 200, "chicken breast": 100, "tofu": 200, "cottage cheese": 200}


async def test_the_shopping_draft_names_the_add_ons_in_german(hass: HomeAssistant, week: FakePlan, lists: Lists) -> None:
    result = await call(hass, "protein_plan")
    draft = {d["key"]: d for d in result["shopping_draft"]}  # type: ignore[index]
    assert [(d["name"], d["amount"], d["unit"]) for d in draft.values()] == [("Eier", 4, "pcs"), ("Skyr", 150, "g"), ("Magerquark", 100, "g")]


async def test_stock_and_open_list_items_are_subtracted_by_german_name(hass: HomeAssistant, week: FakePlan, lists: Lists) -> None:
    lists.items["todo.vorrat"] = [{"summary": "eier", "description": "3 Stück", "status": "needs_action"}]
    lists.items["todo.shopping_list"] = [
        {"summary": "SKYR", "status": "needs_action"},  # no quantity: counts as covered
        {"summary": "Magerquark", "description": "40 g", "status": "needs_action"},
        {"summary": "Eier", "description": "10", "status": "completed"},  # done items do not count
    ]
    result = await call(hass, "protein_plan")
    draft = {d["key"]: d for d in result["shopping_draft"]}  # type: ignore[index]
    assert (draft["eggs"]["amount"], draft["eggs"]["needed"], draft["eggs"]["in_stock"]) == (1, 4, 3)
    assert "skyr" not in draft
    assert (draft["quark"]["amount"], draft["quark"]["on_list"]) == (60, 40)
    assert ("todo.vorrat", ["needs_action"]) in lists.reads and ("todo.shopping_list", ["needs_action"]) in lists.reads


async def test_nothing_is_written_anywhere(hass: HomeAssistant, week: FakePlan, lists: Lists, setup: Any) -> None:
    store = setup.runtime_data.manager.store
    before = (list(store.entries), dict(store.recipes))
    await call(hass, "protein_plan")
    assert lists.writes == [] and (list(store.entries), dict(store.recipes)) == before


async def test_the_speech_names_the_add_ons_in_spoken_units(hass: HomeAssistant, week: FakePlan, lists: Lists) -> None:
    result = await call(hass, "protein_plan")
    assert result["speech"] == (  # type: ignore[index]
        "This week 3 meals are low in protein. I'd add 4 eggs, 150 grams of skyr and 100 grams of quark "
        "to the shopping list. Shall I?"
    )


async def test_speech_for_one_meal_and_for_everything_covered(hass: HomeAssistant, week: FakePlan, lists: Lists, setup: Any, preperoni: FakePreperoni) -> None:
    for rid in ("r1", "r2", "r3"):
        seed(setup, preperoni, rid, 30)
    assert (await call(hass, "protein_plan"))["speech"] == "All meals this week have enough protein."  # type: ignore[index]
    seed(setup, preperoni, "r2", 18)
    lists.items["todo.vorrat"] = [{"summary": "Eier", "description": "6 Stück", "status": "needs_action"}]
    result = await call(hass, "protein_plan")
    assert result["shopping_draft"] == []  # type: ignore[index]
    assert result["speech"] == "This week 1 meal is low in protein, and the add-ons are already in stock or on the list."  # type: ignore[index]
    lists.items["todo.vorrat"] = []
    assert (await call(hass, "protein_plan"))["speech"] == (  # type: ignore[index]
        "This week 1 meal is low in protein. I'd add 2 eggs to the shopping list. Shall I?"
    )


async def test_without_a_plan_the_speech_says_so(hass: HomeAssistant, lists: Lists) -> None:
    result = await call(hass, "protein_plan")
    assert result == {"low_protein": [], "shopping_draft": [], "speech": "I can't see this week's plan."}
