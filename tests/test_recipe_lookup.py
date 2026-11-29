"""Recipe lookup through the preperoni integration (fake services; real shapes are not known)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import FakeAI, FakePreperoni, call, set_today

pytestmark = pytest.mark.usefixtures("setup")

SERVING = {"kcal_per_serving": 450, "color": "green"}
PORTION = {"kcal": 520, "confidence": "medium"}
PLAIN = {"kcal": 500, "color": "yellow", "confidence": "low"}


async def log(hass: HomeAssistant, food: str = "lentil curry") -> dict[str, Any]:
    return (await call(hass, "log", food=food, unit="plate"))["entry"]


# --- service missing -----------------------------------------------------


async def test_without_the_preperoni_services_matching_is_skipped(
    hass: HomeAssistant, ai: FakeAI, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    set_today(hass, "Lentil Curry", id="r1")
    ai.queue(PLAIN, PLAIN)

    first = await log(hass)
    second = await log(hass)

    assert first["recipe_id"] is None and second["recipe_id"] is None
    assert ai.fields(ai.tasks[0]) == {"kcal", "color", "confidence", "lighter_swap", "water_ml", "unit", "food_key"}
    notes = [r for r in caplog.records if "preperoni" in r.getMessage().lower() and r.levelno == logging.DEBUG]
    assert len(notes) == 1  # logged once, not on every entry
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING and "preperoni" in r.getMessage().lower()]


# --- search ---------------------------------------------------------------


async def test_search_hit_uses_the_query_and_the_recipe(hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni) -> None:
    ai.queue(SERVING, PORTION)
    entry = await log(hass, "Lentil curry")

    assert preperoni.search_calls == [{"query": "Lentil curry"}]
    assert preperoni.get_calls == [{"recipe_id": "r1"}]
    assert entry["recipe_id"] == "r1"
    assert "red lentils" in ai.tasks[0].instructions and "4 servings" in ai.tasks[0].instructions


@pytest.mark.parametrize("shape", ["recipes", "results"])
async def test_both_search_response_keys_work(hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni, shape: str) -> None:
    preperoni.search_shape = shape
    ai.queue(SERVING, PORTION)
    assert (await log(hass))["recipe_id"] == "r1"


async def test_search_without_a_good_title_match_estimates_plainly(
    hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni
) -> None:
    ai.queue(PLAIN)
    entry = await log(hass, "pizza")
    assert entry["recipe_id"] is None
    assert preperoni.get_calls == []


async def test_search_results_with_details_need_no_get_recipe(hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni) -> None:
    preperoni.search_includes_details = True
    ai.queue(SERVING, PORTION)
    await log(hass)
    assert preperoni.get_calls == []
    assert "coconut milk" in ai.tasks[0].instructions


# --- get_recipe field names and shapes -----------------------------------


async def test_get_recipe_retries_with_id_when_recipe_id_is_rejected(
    hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni
) -> None:
    preperoni.set_id_field("id")
    ai.queue(SERVING, PORTION)
    entry = await log(hass)
    assert preperoni.get_calls == [{"id": "r1"}]
    assert entry["recipe_id"] == "r1"
    assert "red lentils" in ai.tasks[0].instructions


async def test_get_recipe_uses_recipe_id_first(hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni) -> None:
    ai.queue(SERVING, PORTION)
    await log(hass)
    assert preperoni.get_calls == [{"recipe_id": "r1"}]


@pytest.mark.parametrize("shape", ["recipe", "top"])
async def test_details_under_recipe_or_at_top_level(hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni, shape: str) -> None:
    preperoni.detail_shape = shape
    ai.queue(SERVING, PORTION)
    await log(hass)
    assert "coconut milk" in ai.tasks[0].instructions


async def test_ingredient_dicts_are_accepted(hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni) -> None:
    preperoni.recipes[0]["ingredients"] = [{"name": "red lentils", "amount": 200, "unit": "g"}]
    ai.queue(SERVING, PORTION)
    await log(hass)
    assert "200 g red lentils" in ai.tasks[0].instructions


# --- cache -----------------------------------------------------------------


async def test_cached_kcal_spares_get_recipe_and_the_estimate(hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni) -> None:
    ai.queue(SERVING, PORTION, {"kcal": 300, "confidence": "high"})
    await log(hass)
    await log(hass)
    assert len(preperoni.get_calls) == 1
    assert len(ai.tasks) == 3  # one serving estimate, two portion estimates
    assert len(preperoni.search_calls) == 2  # there is no list cache any more


# --- today's meal -----------------------------------------------------------


async def test_todays_meal_by_title_uses_the_sensor_attributes(hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni) -> None:
    set_today(hass, "Lentil Curry", title="Lentil Curry", id="r1", servings=4, ingredients=["red lentils", "tofu"])
    ai.queue(SERVING, PORTION)

    entry = await log(hass, "lentil curry")

    assert entry["recipe_id"] == "r1"
    assert preperoni.search_calls == [] and preperoni.get_calls == []
    assert "tofu" in ai.tasks[0].instructions


@pytest.mark.parametrize("keyword", ["dinner", "Lunch", "Abendessen", "mittagessen", "Today's meal", "today's meal"])
async def test_todays_meal_by_keyword(hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni, keyword: str) -> None:
    set_today(hass, "Pumpkin Soup", title="Pumpkin Soup", id="r2", servings=2, ingredients=["pumpkin"])
    ai.queue({"kcal_per_serving": 300, "color": "green"}, PORTION)

    entry = await log(hass, keyword)

    assert entry["recipe_id"] == "r2"
    assert preperoni.search_calls == []


async def test_keyword_without_a_meal_today_falls_back_to_plain_estimate(
    hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni
) -> None:
    set_today(hass, "unknown")
    ai.queue(PLAIN)
    assert (await log(hass, "dinner"))["recipe_id"] is None


@pytest.mark.parametrize(
    "attributes",
    [{"name": "Lentil Curry"}, {}],
    ids=["name attribute", "state only"],
)
async def test_title_comes_from_title_name_or_state(
    hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni, attributes: dict[str, Any]
) -> None:
    set_today(hass, "Lentil Curry", id="r1", **attributes)
    ai.queue(SERVING, PORTION)
    assert (await log(hass, "lentil curry"))["recipe_id"] == "r1"
    assert preperoni.get_calls == [{"recipe_id": "r1"}]  # no ingredients in the attributes


async def test_recipe_id_attribute_is_accepted(hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni) -> None:
    set_today(hass, "Lentil Curry", recipe_id="r1", servings=4, ingredients=["x"])
    ai.queue(SERVING, PORTION)
    assert (await log(hass, "lentil curry"))["recipe_id"] == "r1"
    assert preperoni.get_calls == []


async def test_todays_meal_without_id_is_found_by_searching_its_title(
    hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni
) -> None:
    set_today(hass, "Lentil Curry")
    ai.queue(SERVING, PORTION)
    entry = await log(hass, "dinner")
    assert entry["recipe_id"] == "r1"
    assert preperoni.search_calls == [{"query": "Lentil Curry"}]


async def test_other_food_ignores_todays_meal_and_searches(hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni) -> None:
    set_today(hass, "Lentil Curry", id="r1", servings=4, ingredients=["x"])
    ai.queue({"kcal_per_serving": 300, "color": "green"}, PORTION)
    entry = await log(hass, "pumpkin soup")
    assert entry["recipe_id"] == "r2"
    assert preperoni.search_calls == [{"query": "pumpkin soup"}]


@pytest.mark.parametrize("state", ["unavailable", "unknown"])
async def test_unavailable_todays_meal_is_ignored(hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni, state: str) -> None:
    set_today(hass, state)
    ai.queue(SERVING, PORTION)
    assert (await log(hass, "lentil curry"))["recipe_id"] == "r1"
    assert preperoni.search_calls == [{"query": "lentil curry"}]


# --- unexpected shapes ------------------------------------------------------


async def test_unexpected_search_shape_falls_back_and_warns_with_the_keys(
    hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni, caplog: pytest.LogCaptureFixture
) -> None:
    preperoni.search_shape = "unexpected"
    ai.queue(PLAIN)

    entry = await log(hass)

    assert entry["recipe_id"] is None
    assert ai.fields(ai.tasks[0]) == {"kcal", "color", "confidence", "lighter_swap", "water_ml", "unit", "food_key"}
    warning = next(r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and "preperoni" in r.getMessage().lower())
    assert "hits" in warning and "total" in warning


async def test_unexpected_details_shape_falls_back_and_warns(
    hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni, caplog: pytest.LogCaptureFixture
) -> None:
    preperoni.detail_shape = "unexpected"
    ai.queue(PLAIN)

    entry = await log(hass)

    assert entry["recipe_id"] is None
    assert any("name_only" in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)


async def test_failing_search_service_falls_back(hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni) -> None:
    preperoni.search_shape = "error"
    ai.queue(PLAIN)
    assert (await log(hass))["recipe_id"] is None


async def test_failing_get_recipe_falls_back(hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni) -> None:
    preperoni.hass.services.async_remove("preperoni", "get_recipe")
    ai.queue(PLAIN)
    assert (await log(hass))["recipe_id"] is None


# --- photo ------------------------------------------------------------------


ID = "media-source://media_source/local/food_intake"
ANSWER = {
    "food": "lentil curry", "kcal_total_plate": 800, "fraction_eaten": 1.0, "kcal_eaten": 800,
    "color": "green", "confidence": "high", "recipe_match_hint": "Lentil Curry",
}


@pytest.fixture
def photo(setup: MockConfigEntry, media_dir: Path) -> None:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "before.jpg").write_bytes(b"\xff\xd8jpeg")


@pytest.mark.usefixtures("photo")
async def test_photo_prompt_lists_todays_meal_and_recent_recipes_without_searching(
    hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni
) -> None:
    ai.queue(SERVING, PORTION)
    await log(hass)  # a recent entry with recipe r1
    searches = len(preperoni.search_calls)
    set_today(hass, "Pumpkin Soup", id="r2")
    ai.queue({**ANSWER, "recipe_match_hint": ""})

    await call(hass, "log_photo", confirm=True, before=f"{ID}/before.jpg")

    instructions = ai.tasks[-1].instructions
    assert "Pumpkin Soup" in instructions and "Lentil Curry" in instructions
    assert len(preperoni.search_calls) == searches


@pytest.mark.usefixtures("photo")
async def test_photo_hint_is_resolved_through_search(hass: HomeAssistant, ai: FakeAI, preperoni: FakePreperoni) -> None:
    ai.queue(dict(ANSWER))
    resp = await call(hass, "log_photo", confirm=True, before=f"{ID}/before.jpg")
    assert resp["entry"]["recipe_id"] == "r1"
    assert preperoni.search_calls == [{"query": "Lentil Curry"}]


@pytest.mark.usefixtures("photo")
async def test_photo_without_preperoni_still_works(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue(dict(ANSWER))
    resp = await call(hass, "log_photo", confirm=True, before=f"{ID}/before.jpg")
    assert resp["entry"]["recipe_id"] is None


# --- old config entries ------------------------------------------------------


async def test_old_entry_with_removed_keys_still_loads(
    hass: HomeAssistant, ai: FakeAI, config_data: dict[str, Any], setup: MockConfigEntry
) -> None:
    await hass.config_entries.async_unload(setup.entry_id)
    await hass.config_entries.async_remove(setup.entry_id)
    old = MockConfigEntry(
        domain="food_intake",
        data={**config_data, "preperoni_url": "https://old.example.com", "preperoni_token": "old-token"},
    )
    old.add_to_hass(hass)
    assert await hass.config_entries.async_setup(old.entry_id)
    await hass.async_block_till_done()

    assert old.state is ConfigEntryState.LOADED
    resp = await call(hass, "log", food="soup", kcal=100, color="green")
    assert resp["entry"]["kcal"] == 100


async def test_old_entry_options_flow_still_works(hass: HomeAssistant, config_data: dict[str, Any], setup: MockConfigEntry) -> None:
    hass.config_entries.async_update_entry(
        setup, data={**setup.data, "preperoni_url": "https://old.example.com", "preperoni_token": "t"}
    )
    result = await hass.config_entries.options.async_init(setup.entry_id)
    assert not {"preperoni_url", "preperoni_token"} & {str(k) for k in result["data_schema"].schema}
