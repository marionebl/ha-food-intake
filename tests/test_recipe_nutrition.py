"""The preperoni adapter against the real shapes, and per-serving nutrition of recipes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import probatio
import pytest

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.food_intake import recipes

from .conftest import FakeAI, FakePreperoni, call, local, set_today

pytestmark = pytest.mark.usefixtures("setup")

ID = "media-source://media_source/local/food_intake"
NUTRITION = {"kcal_per_serving": 450, "protein_g": 22, "carbs_g": 50, "fat_g": 15, "color": "green"}
REAL_RECIPE = {
    "id": "r1", "title": "Linsencurry", "servings": 4, "total_time_min": 35, "tags": ["green", "kids"],
    "photo": "/local/preperoni/img/r1.jpg",
    "ingredients": [
        {"name": "Linsen, rot", "quantity": 200, "unit": "g", "raw": "200 g rote Linsen"},
        {"name": "Kokosmilch", "quantity": 400, "unit": "ml", "raw": ""},
        {"name": "Eier", "quantity": 2, "unit": "none", "raw": ""},
        {"name": "Salz", "quantity": None, "unit": "none", "raw": "Salz"},
    ],
}
PLAN = {
    "exists": True, "rev": 7,
    "data": {
        "weekKey": "2026-48", "recipeIds": ["r1", "r2", "r3"],
        "days": {"r1": "sat", "r2": "sun", "r3": "sun-dessert"}, "status": {"r2": "discarded"}, "cookedAt": {},
    },
}


class FakePlan:
    def __init__(self, hass: HomeAssistant) -> None:
        self.calls: list[str] = []
        self.response: dict[str, Any] = PLAN
        hass.services.async_register(
            "preperoni", "doc_get", self._get,
            schema=probatio.Schema({probatio.Required("path"): str}), supports_response=SupportsResponse.ONLY,
        )

    async def _get(self, call_: ServiceCall) -> dict[str, Any]:
        self.calls.append(call_.data["path"])
        return self.response


@pytest.fixture
def plan(hass: HomeAssistant, preperoni: FakePreperoni) -> FakePlan:
    preperoni.recipes = [
        {**REAL_RECIPE},
        {**REAL_RECIPE, "id": "r2", "title": "Grießnockerl", "ingredients": [{"name": "Grieß", "quantity": 100, "unit": "g", "raw": "100 g Grieß"}]},
        {**REAL_RECIPE, "id": "r3", "title": "Apfelkuchen", "ingredients": [{"name": "Apfel", "quantity": 3, "unit": "none", "raw": ""}]},
    ]
    hass.states.async_set("sensor.preperoni_week", "2026-48")
    return FakePlan(hass)


# --- the adapter -------------------------------------------------------------------------------------------


def test_a_real_recipe_gives_raw_ingredient_strings_tags_and_photo() -> None:
    recipe = recipes.parse_recipe({"recipe": REAL_RECIPE})
    assert recipe["ingredients"] == ["200 g rote Linsen", "400 ml Kokosmilch", "2 Eier", "Salz"]
    assert recipe["tags"] == ["green", "kids"] and recipe["photo"] == "/local/preperoni/img/r1.jpg"
    assert (recipe["id"], recipe["servings"]) == ("r1", 4)


def test_the_plan_document_is_read() -> None:
    plan = recipes.parse_plan(PLAN)
    assert plan == {
        "week": "2026-48", "recipe_ids": ["r1", "r2", "r3"],
        "days": {"r1": "sat", "r2": "sun", "r3": "sun-dessert"}, "status": {"r2": "discarded"},
    }
    assert recipes.parse_plan({"exists": False, "data": None, "rev": 0}) is None
    assert recipes.parse_plan("nonsense") is None


async def test_the_today_sensor_gives_id_image_and_ingredients(hass: HomeAssistant, setup: Any) -> None:
    set_today(hass, "Linsencurry", recipe_id="r1", title="Linsencurry", servings=4, image_url="/local/preperoni/img/r1.jpg", week="2026-48",
              ingredients=[{"name": "Kokosmilch", "quantity": 400, "unit": "ml", "raw": "400 ml Kokosmilch"}])
    today = setup.runtime_data.manager._recipes._today()
    assert (today["id"], today["title"], today["image_url"]) == ("r1", "Linsencurry", "/local/preperoni/img/r1.jpg")
    assert today["ingredients"] == ["400 ml Kokosmilch"]


async def test_the_plan_comes_from_the_week_sensor(hass: HomeAssistant, plan: FakePlan, setup: Any) -> None:
    found = await setup.runtime_data.manager._recipes.async_plan()
    assert found["recipe_ids"] == ["r1", "r2", "r3"] and plan.calls == ["plans/2026-48"]
    hass.states.async_remove("sensor.preperoni_week")
    assert await setup.runtime_data.manager._recipes.async_plan() is None


# --- the nutrition of a recipe -----------------------------------------------------------------------------


async def test_the_nutrition_is_estimated_once_and_cached(hass: HomeAssistant, ai: FakeAI, plan: FakePlan) -> None:
    ai.queue(dict(NUTRITION))
    first = await call(hass, "recipe_nutrition", recipe_id="r1")
    assert first == {
        "recipe_id": "r1", "title": "Linsencurry", "servings": 4, "kcal_per_serving": 450, "protein_g_per_serving": 22,
        "carbs_g_per_serving": 50, "fat_g_per_serving": 15, "color": "green", "cached": False,
    }
    task = ai.tasks[0]
    assert ai.fields(task) == {"kcal_per_serving", "protein_g", "carbs_g", "fat_g", "color"}
    assert "200 g rote Linsen" in task.instructions and "Linsencurry" in task.instructions and "4 servings" in task.instructions
    assert "German" in task.instructions
    again = await call(hass, "recipe_nutrition", recipe_id="r1")
    assert again["cached"] is True and again["kcal_per_serving"] == 450 and len(ai.tasks) == 1


async def test_changed_ingredients_make_the_cache_stale(hass: HomeAssistant, ai: FakeAI, plan: FakePlan, preperoni: FakePreperoni) -> None:
    ai.queue(dict(NUTRITION), {**NUTRITION, "kcal_per_serving": 520})
    await call(hass, "recipe_nutrition", recipe_id="r1")
    preperoni.recipes[0] = {**REAL_RECIPE, "ingredients": [*REAL_RECIPE["ingredients"], {"name": "Sahne", "quantity": 100, "unit": "ml", "raw": "100 ml Sahne"}]}
    changed = await call(hass, "recipe_nutrition", recipe_id="r1")
    assert (changed["kcal_per_serving"], changed["cached"]) == (520, False) and len(ai.tasks) == 2


async def test_precompute_covers_the_plan_without_the_discarded_at_five_and_on_a_week_change(
    hass: HomeAssistant, ai: FakeAI, plan: FakePlan, freezer: Any
) -> None:
    ai.queue(dict(NUTRITION), {**NUTRITION, "kcal_per_serving": 380})
    freezer.move_to("2026-11-29 05:00:00+01:00")
    async_fire_time_changed(hass, local(2026, 11, 29, 5, 0, 0))
    await hass.async_block_till_done()
    assert len(ai.tasks) == 2 and plan.calls == ["plans/2026-48"]
    store = hass.config_entries.async_loaded_entries("food_intake")[0].runtime_data.manager.store
    assert set(store.recipes) == {"r1", "r3"} and store.recipes["r3"]["kcal_per_serving"] == 380
    assert store.recipes["r1"]["protein_g"] == 22 and store.recipes["r1"]["ingredients_hash"]
    hass.states.async_set("sensor.preperoni_week", "2026-49")
    await hass.async_block_till_done()
    assert len(ai.tasks) == 2 and plan.calls == ["plans/2026-48", "plans/2026-49"]  # all cached
    plan.response = {**PLAN, "data": {**PLAN["data"], "status": {}}}
    ai.queue({**NUTRITION, "kcal_per_serving": 600})
    hass.states.async_set("sensor.preperoni_week", "2026-50")
    await hass.async_block_till_done()
    assert len(ai.tasks) == 3 and store.recipes["r2"]["kcal_per_serving"] == 600


# --- logging and photos use the nutrition ------------------------------------------------------------------------


async def test_a_plate_of_todays_meal_uses_the_serving_nutrition_without_an_estimate(hass: HomeAssistant, ai: FakeAI, plan: FakePlan) -> None:
    set_today(hass, "Linsencurry", recipe_id="r1", title="Linsencurry", servings=4)
    ai.queue(dict(NUTRITION))
    entry = (await call(hass, "log", food="today's meal", amount=1, unit="plate"))["entry"]  # type: ignore[index]
    assert (entry["kcal"], entry["protein_g"], entry["recipe_id"], entry["color"]) == (450, 22, "r1", "green")
    assert [t.name.split(": ")[1] for t in ai.tasks] == ["estimate recipe"]
    entry = (await call(hass, "log", food="dinner", amount=2, unit="servings"))["entry"]  # type: ignore[index]
    assert (entry["kcal"], entry["protein_g"]) == (900, 44) and len(ai.tasks) == 1


async def test_a_bowl_uses_the_learned_vessel_factor_and_other_units_still_ask_the_ai(hass: HomeAssistant, ai: FakeAI, plan: FakePlan) -> None:
    await call(hass, "set_container", container="bowl", factor=0.5)
    ai.queue(dict(NUTRITION))
    entry = (await call(hass, "log", food="Linsencurry", amount=1, unit="bowl"))["entry"]  # type: ignore[index]
    assert (entry["kcal"], entry["protein_g"]) == (225, 11)
    ai.queue({"kcal": 130, "confidence": "high"})
    entry = (await call(hass, "log", food="Linsencurry", amount=1, unit="slice"))["entry"]  # type: ignore[index]
    assert entry["kcal"] == 130 and ai.tasks[-1].name.endswith("estimate portion")


@pytest.fixture
def photo(setup: object, media_dir: Path) -> None:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "before.jpg").write_bytes(b"\xff\xd8jpeg")


PHOTO = {"food": "Linsencurry", "fraction_eaten": 1, "kcal_eaten": 999, "color": "yellow", "confidence": "high", "recipe_match_hint": "Linsencurry", "unit": "plate", "water_ml": 0}


@pytest.mark.usefixtures("photo")
async def test_a_photo_of_a_cached_recipe_uses_its_nutrition_and_an_uncached_one_keeps_the_estimate(
    hass: HomeAssistant, ai: FakeAI, plan: FakePlan
) -> None:
    ai.queue(dict(PHOTO))
    pending = (await call(hass, "log_photo", before=f"{ID}/before.jpg"))["pending"]  # type: ignore[index]
    assert pending["kcal"] == 999 and pending["recipe_id"] == "r1" and len(ai.tasks) == 1  # not cached: no extra call
    await call(hass, "confirm_pending")
    ai.queue(dict(NUTRITION))
    await call(hass, "recipe_nutrition", recipe_id="r1")
    ai.queue({**PHOTO, "fraction_eaten": 0.5})
    pending = (await call(hass, "log_photo", before=f"{ID}/before.jpg"))["pending"]  # type: ignore[index]
    assert (pending["kcal"], pending["protein_g"], pending["amount"]) == (225, 11, 0.5)
