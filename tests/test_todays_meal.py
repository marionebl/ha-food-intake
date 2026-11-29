"""sensor.food_intake_todays_meal: the planned meal with its nutrition, from the cache only."""

from __future__ import annotations

import pytest

from homeassistant.core import HomeAssistant

from .conftest import FakeAI, FakePlan, FakePreperoni, call, set_today
from .test_recipe_nutrition import NUTRITION

pytestmark = pytest.mark.usefixtures("setup")

ENTITY = "sensor.food_intake_todays_meal"
IMAGE = "/local/preperoni/img/r1.jpg"


async def test_without_a_meal_the_state_is_none(hass: HomeAssistant) -> None:
    state = hass.states.get(ENTITY)
    assert state is not None and state.state == "none"
    assert "recipe_id" not in state.attributes


async def test_the_meal_gives_title_id_and_image_without_any_ai_call(hass: HomeAssistant, ai: FakeAI, plan: FakePlan) -> None:
    set_today(hass, "Linsencurry", recipe_id="r1", title="Linsencurry", servings=4, image_url=IMAGE)
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY)
    assert state.state == "Linsencurry"  # type: ignore[union-attr]
    assert (state.attributes["recipe_id"], state.attributes["image_url"]) == ("r1", IMAGE)  # type: ignore[union-attr]
    assert state.attributes["kcal_per_serving"] is None  # type: ignore[union-attr]
    assert ai.tasks == []


async def test_the_nutrition_appears_once_it_is_cached_and_nothing_is_estimated_by_the_sensor(
    hass: HomeAssistant, ai: FakeAI, plan: FakePlan
) -> None:
    set_today(hass, "Linsencurry", recipe_id="r1", title="Linsencurry", servings=4, image_url=IMAGE)
    await hass.async_block_till_done()
    ai.queue(dict(NUTRITION))
    await call(hass, "recipe_nutrition", recipe_id="r1")
    await hass.async_block_till_done()
    attrs = hass.states.get(ENTITY).attributes  # type: ignore[union-attr]
    assert (attrs["kcal_per_serving"], attrs["protein_g_per_serving"], attrs["carbs_g_per_serving"]) == (450, 22, 50)
    assert len(ai.tasks) == 1


async def test_a_new_meal_or_an_unavailable_sensor_changes_the_state(hass: HomeAssistant, preperoni: FakePreperoni) -> None:
    set_today(hass, "Linsencurry", recipe_id="r1")
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == "Linsencurry"  # type: ignore[union-attr]
    set_today(hass, "Pumpkin Soup", recipe_id="r2")
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["recipe_id"] == "r2"  # type: ignore[union-attr]
    set_today(hass, "unavailable")
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == "none"  # type: ignore[union-attr]
