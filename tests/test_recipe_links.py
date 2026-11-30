"""Deep links into the Preperoni web app next to every recipe id."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from homeassistant.core import HomeAssistant

from custom_components.food_intake.recipes import recipe_link

from .conftest import FakeAI, FakePlan, FakePreperoni, call
from .test_meal_ideas import LUNCH, ideas, status
from .test_recognition_priors import ID, PHOTO
from .test_protein_plan import seed

pytestmark = pytest.mark.usefixtures("setup")

BASE = "https://preperoni-gamma.vercel.app"
R1 = f"{BASE}/recipes/r1"


def test_the_link_is_the_base_plus_recipes_and_the_id() -> None:
    assert recipe_link(BASE, "r1") == R1
    assert recipe_link(f"{BASE}/", "r1") == R1  # no double slash
    assert recipe_link(f"  {BASE}/  ", "a b") == f"{BASE}/recipes/a%20b"  # trimmed, id escaped


@pytest.mark.parametrize(("base", "rid"), [(BASE, None), (BASE, ""), ("", "r1"), ("   ", "r1")])
def test_no_id_or_no_base_means_no_link(base: str, rid: str | None) -> None:
    assert recipe_link(base, rid) is None


async def test_a_logged_recipe_entry_has_the_default_link(hass: HomeAssistant, ai: FakeAI, week: FakePlan, setup: Any, preperoni: FakePreperoni) -> None:
    seed(setup, preperoni, "r4", 20, kcal=400)
    resp = await call(hass, "log", food="Tomaten Suppe", unit="plate")
    assert resp["entry"]["recipe_id"] == "r4" and resp["entry"]["recipe_url"] == f"{BASE}/recipes/r4"  # type: ignore[index]


async def test_an_entry_without_a_recipe_has_a_null_link(hass: HomeAssistant, ai: FakeAI) -> None:
    resp = await call(hass, "log", food="apple", kcal=80, color="green")
    assert resp["entry"]["recipe_id"] is None and resp["entry"]["recipe_url"] is None  # type: ignore[index]


async def test_the_option_changes_the_base_and_blank_turns_links_off(hass: HomeAssistant, ai: FakeAI, week: FakePlan, setup: Any, preperoni: FakePreperoni) -> None:
    for value, expected in (("https://example.test/app/", "https://example.test/app/recipes/r4"), ("", None)):
        hass.config_entries.async_update_entry(setup, options={"preperoni_url": value})  # reloads the entry
        await hass.async_block_till_done()
        seed(setup, preperoni, "r4", 20, kcal=400)
        resp = await call(hass, "log", food="Tomaten Suppe", unit="plate")
        assert resp["entry"]["recipe_id"] == "r4" and resp["entry"]["recipe_url"] == expected  # type: ignore[index]
        assert (await call(hass, "list_entries"))["entries"][-1]["recipe_url"] == expected  # type: ignore[index]


async def test_list_entries_and_status_carry_the_link(hass: HomeAssistant, ai: FakeAI, week: FakePlan, setup: Any, preperoni: FakePreperoni) -> None:
    seed(setup, preperoni, "r4", 20, kcal=400)
    await call(hass, "log", food="Tomaten Suppe", unit="plate")
    await call(hass, "log", food="apple", kcal=80, color="green")
    listed = (await call(hass, "list_entries"))["entries"]  # type: ignore[index]
    assert [e["recipe_url"] for e in listed] == [f"{BASE}/recipes/r4", None]
    current = (await call(hass, "status"))["entries"]  # type: ignore[index]
    assert [e["recipe_url"] for e in current] == [f"{BASE}/recipes/r4", None]
    assert "recipe_url" not in setup.runtime_data.manager.store.entries[0]  # derived, never stored


async def test_a_pending_photo_proposal_carries_the_link(hass: HomeAssistant, ai: FakeAI, week: FakePlan, photos: Path, setup: Any, preperoni: FakePreperoni) -> None:
    seed(setup, preperoni, "r4", 20, kcal=400)
    ai.queue({**PHOTO, "recipe_match_hint": "Rote-Linsen-Tomaten-Suppe"})
    resp = await call(hass, "log_photo", before=f"{ID}/p.jpg")
    assert resp["pending"]["recipe_id"] == "r4" and resp["pending"]["recipe_url"] == f"{BASE}/recipes/r4"  # type: ignore[index]
    ai.queue(ideas("Skyr bowl|stock|200 g skyr|450|35|yellow|"))  # status asks for lunch ideas at noon
    pending = (await call(hass, "status"))["pending"]  # type: ignore[index]
    assert [p["recipe_url"] for p in pending] == [f"{BASE}/recipes/r4"]
    assert "recipe_url" not in setup.runtime_data.manager.store.pending()[0]


async def test_the_todays_meal_sensor_has_the_url(hass: HomeAssistant, week: FakePlan) -> None:
    await hass.async_block_till_done()
    attrs = hass.states.get("sensor.food_intake_todays_meal").attributes  # type: ignore[union-attr]
    assert attrs["recipe_id"] == "r1" and attrs["url"] == R1


async def test_the_sensor_has_no_url_without_a_recipe_id(hass: HomeAssistant, week: FakePlan) -> None:
    hass.states.async_set("sensor.preperoni_today", "Mystery", {"title": "Mystery"})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.food_intake_todays_meal").attributes.get("url") is None  # type: ignore[union-attr]


async def test_planned_and_week_ideas_have_recipe_id_and_url_and_others_do_not(
    hass: HomeAssistant, ai: FakeAI, week: FakePlan, freezer: Any, setup: Any, preperoni: FakePreperoni
) -> None:
    seed(setup, preperoni, "r1", 22, kcal=450)
    seed(setup, preperoni, "r3", 8, kcal=380)
    freezer.move_to(LUNCH)
    ai.queue(ideas(
        "Linsencurry|planned|half the rice|650|38|green|",
        "Apfelkuchen|week|a small piece|420|8|yellow|",
        "Skyr bowl|stock|200 g skyr|450|35|yellow|",
    ))
    shown = (await call(hass, "suggest_meal", meal="lunch", count=3))["meal_ideas"]  # type: ignore[index]
    by_title = {i["title"]: i for i in shown}
    assert (by_title["Linsencurry"]["recipe_id"], by_title["Linsencurry"]["recipe_url"]) == ("r1", R1)
    assert (by_title["Apfelkuchen"]["recipe_id"], by_title["Apfelkuchen"]["recipe_url"]) == ("r3", f"{BASE}/recipes/r3")
    assert "recipe_url" not in by_title["Skyr bowl"] and "recipe_id" not in by_title["Skyr bowl"]


async def test_the_context_text_and_the_speech_never_contain_links(
    hass: HomeAssistant, ai: FakeAI, week: FakePlan, freezer: Any, setup: Any, preperoni: FakePreperoni
) -> None:
    seed(setup, preperoni, "r1", 22, kcal=450)
    freezer.move_to(LUNCH)
    ai.queue(ideas("Linsencurry|planned|half the rice|650|38|green|"))
    result = await status(hass)
    await hass.async_block_till_done()
    context = hass.states.get("sensor.food_intake_context").attributes["text"]  # type: ignore[union-attr]
    assert "Linsencurry" in context
    for text in (context, result["speech"], (await call(hass, "suggest_meal", meal="lunch", count=2))["speech"]):  # type: ignore[index]
        assert "http" not in text and "recipes/" not in text and "vercel" not in text


