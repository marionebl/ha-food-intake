"""Tests for the water goal and the speech for low-calorie drinks."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from homeassistant.core import HomeAssistant

from custom_components.food_intake import feedback

from .conftest import FakeAI, call

pytestmark = pytest.mark.usefixtures("setup")


async def test_status_has_the_goal_and_what_is_left(hass: HomeAssistant) -> None:
    status = await call(hass, "status")
    assert (status["water_goal_ml"], status["water_left_ml"]) == (2000, 2000)
    await call(hass, "log", food="water", amount=750, unit="ml")
    assert (await call(hass, "status"))["water_left_ml"] == 1250
    await call(hass, "log", food="water", amount=1500, unit="ml")
    status = await call(hass, "status")
    assert (status["water_ml"], status["water_left_ml"]) == (2250, 0)


async def test_the_goal_follows_the_option(hass: HomeAssistant, setup) -> None:
    hass.config_entries.async_update_entry(setup, options={"water_goal_ml": 1500})
    await hass.async_block_till_done()
    status = await call(hass, "status")
    assert (status["water_goal_ml"], status["water_left_ml"]) == (1500, 1500)


async def test_a_glass_after_a_litre_says_what_is_to_go(hass: HomeAssistant) -> None:
    await call(hass, "log", food="water", amount=1, unit="l")
    resp = await call(hass, "log", food="water", amount=250, unit="ml")
    assert resp["speech"] == "Logged: water, 250 millilitres. 1.2 litres of water today, about 0.8 litres to go."


async def test_black_coffee_is_a_drink(hass: HomeAssistant) -> None:
    await call(hass, "log", food="water", amount=500, unit="ml")
    resp = await call(hass, "log", food="black coffee", amount=200, unit="ml", kcal=2, color="green", water_ml=200)
    assert resp["speech"] == "Logged: black coffee, 200 millilitres. 0.7 litres of water today, about 1.3 litres to go."
    assert resp["nudge"] is None


async def test_a_drink_gets_no_kcal_range_colour_or_nudge_lines(hass: HomeAssistant) -> None:
    resp = await call(hass, "log", food="cola zero", amount=330, unit="ml", kcal=1, color="orange", water_ml=330)
    assert resp["speech"] == "Logged: cola zero, 330 millilitres. 0.3 litres of water today, about 1.7 litres to go."
    assert resp["nudge"] is None


async def test_the_limit_is_20_kcal(hass: HomeAssistant) -> None:
    resp = await call(hass, "log", food="tea", amount=1, unit="cup", kcal=20, color="green", water_ml=200)
    assert resp["speech"] == "Logged: tea, 1 cup. 0.2 litres of water today, about 1.8 litres to go."
    resp = await call(hass, "log", food="latte", amount=1, unit="cup", kcal=21, color="yellow", water_ml=200)
    assert resp["speech"].startswith("Logged: latte, 21 kilocalories. ")
    assert resp["speech"].endswith(" 0.4 litres of water today.")


async def test_a_latte_keeps_the_normal_speech(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({"kcal": 120, "color": "yellow", "confidence": "medium", "water_ml": 200})
    resp = await call(hass, "log", food="latte")
    assert resp["speech"].startswith("Logged: latte, 120 kilocalories. 1,780 kilocalories left today. ")
    assert resp["speech"].endswith(" 0.2 litres of water today.")


@pytest.mark.parametrize("ml", [2000, 2500])
async def test_reaching_the_goal(hass: HomeAssistant, ml: int) -> None:
    resp = await call(hass, "log", food="water", amount=ml, unit="ml")
    assert resp["speech"] == f"Logged: water, {ml} millilitres. {ml / 1000:.1f} litres of water today. You reached your water goal."


async def test_a_drink_confirmed_from_a_photo_has_the_drink_speech(hass: HomeAssistant, ai: FakeAI, media_dir: Path) -> None:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "p.jpg").write_bytes(b"\xff\xd8jpeg")
    ai.queue({"food": "sparkling water", "kcal_total_plate": 0, "fraction_eaten": 1, "kcal_eaten": 0,
              "color": "green", "confidence": "high", "water_ml": 300})
    await call(hass, "log_photo", before="media-source://media_source/local/food_intake/p.jpg")
    resp = await call(hass, "confirm_pending")
    assert resp["speech"] == "Logged: sparkling water, 1 plate. 0.3 litres of water today, about 1.7 litres to go."


def test_goal_wording_without_a_status_goal_uses_the_default() -> None:
    entry: dict[str, Any] = {"food": "water", "kcal": 0, "color": "green", "id": "w", "amount": 250, "unit": "ml", "water_ml": 250}
    status = {"water_ml": 250, "fast_day": True}
    assert feedback.log_speech(entry, status) == "Logged: water, 250 millilitres. 0.2 litres of water today, about 1.8 litres to go."
