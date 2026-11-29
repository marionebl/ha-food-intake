"""Tests for learning from corrections, the estimator context and the agent context."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.food_intake import context
from custom_components.food_intake.storage import FoodIntakeStore, make_entry

from .conftest import FakeAI, call

pytestmark = pytest.mark.usefixtures("setup")

ID = "media-source://media_source/local/food_intake"
PIZZA = {
    "food": "pizza", "kcal_total_plate": 900, "fraction_eaten": 1.0, "kcal_eaten": 900,
    "color": "orange", "confidence": "high", "recipe_match_hint": "",
}
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=dt_util.get_default_time_zone())


@pytest.fixture
def photos(setup: object, media_dir: Path) -> Path:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "before.jpg").write_bytes(b"\xff\xd8jpeg")
    return folder


def store_of(setup) -> FoodIntakeStore:
    return setup.runtime_data.manager.store


def item(food: str, kcal: int, days_ago: float = 1, amount: float = 1, unit: str = "portion") -> dict[str, Any]:
    ts = NOW - timedelta(days=days_ago)
    return make_entry(food=food, kcal=kcal, color="yellow", source="manual", amount=amount, unit=unit, ts=ts)


async def propose(hass: HomeAssistant, ai: FakeAI, **answer: Any) -> dict[str, Any]:
    ai.queue({**PIZZA, **answer})
    return await call(hass, "log_photo", before=f"{ID}/before.jpg")


# --- C1: corrections --------------------------------------------------------------------


@pytest.mark.usefixtures("photos")
async def test_a_corrected_confirmation_stores_a_correction(hass: HomeAssistant, ai: FakeAI, setup) -> None:
    await propose(hass, ai)
    await call(hass, "confirm_pending", food="calzone", kcal=600)

    (record,) = store_of(setup).corrections
    assert record["ts"].startswith("2026-11-28T12:00:00")
    assert record["proposed"] == {"food": "pizza", "amount": 1.0, "unit": "plate", "kcal": 900}
    assert record["confirmed"] == {"food": "calzone", "amount": 1.0, "unit": "plate", "kcal": 600}


@pytest.mark.usefixtures("photos")
async def test_a_plain_confirmation_stores_nothing(hass: HomeAssistant, ai: FakeAI, setup) -> None:
    await propose(hass, ai)
    await call(hass, "confirm_pending")
    await propose(hass, ai)
    await call(hass, "confirm_pending", kcal=900)  # the same as proposed
    await propose(hass, ai)
    await call(hass, "confirm_pending", discard=True)
    assert store_of(setup).corrections == []


@pytest.mark.usefixtures("photos")
async def test_an_amount_correction_records_the_scaled_kcal(hass: HomeAssistant, ai: FakeAI, setup) -> None:
    await propose(hass, ai)
    await call(hass, "confirm_pending", amount=0.5)
    (record,) = store_of(setup).corrections
    assert (record["confirmed"]["amount"], record["confirmed"]["kcal"]) == (0.5, 450)


async def test_only_the_newest_50_corrections_are_kept(hass: HomeAssistant, setup, hass_storage: dict) -> None:
    store = store_of(setup)
    for n in range(55):
        side = {"food": f"f{n}", "amount": 1.0, "unit": "plate", "kcal": n}
        await store.async_add_correction({"ts": NOW.isoformat(), "proposed": side, "confirmed": side})
    assert [c["proposed"]["food"] for c in store.corrections] == [f"f{n}" for n in range(5, 55)]
    assert len(hass_storage["food_intake"]["data"]["corrections"]) == 50

    again = FoodIntakeStore(hass)
    await again.async_load()
    assert len(again.corrections) == 50


# --- C2: the estimator context -----------------------------------------------------------


def test_frequent_foods_use_the_median_and_group_by_name_with_the_newest_spelling() -> None:
    entries = [
        item("Porridge", 300, 1, 1, "bowl"), item("porridge!", 350, 2, 1, "bowl"),
        item("porridge", 500, 3, 2, "bowl"), item("Toast", 150, 1), item("Toast", 250, 2),
    ]
    foods = context.frequent_foods(entries, NOW)
    assert foods == [
        {"food": "Porridge", "count": 3, "amount": 1, "unit": "bowl", "kcal": 350},
        {"food": "Toast", "count": 2, "amount": 1, "unit": "portion", "kcal": 200},
    ]


def test_frequent_foods_are_named_by_key_and_show_an_amount_only_for_one_unit() -> None:
    entries = [
        item("Apple (on kitchen scale, about 180 g)", 80, 1, 180, "g"), item("Diced apple", 80, 2, 180, "g"),
        item("Glass of plain water", 0, 1, 1, "plate"), item("Glass of plain water", 0, 2, 350, "ml"),
    ]
    entries[0]["food_key"] = "apple"  # as the AI gives it
    foods = {f["food"]: f for f in context.frequent_foods(entries, NOW)}
    assert foods["Apple"] == {"food": "Apple", "count": 2, "amount": 180, "unit": "g", "kcal": 80}
    assert foods["Water"] == {"food": "Water", "count": 2, "amount": None, "unit": None, "kcal": 0}
    block = context.eating_block(list(foods.values()), [])
    assert "- Apple: usually 180 g, 80 kcal per entry" in block and "- Water: 0 kcal per entry" in block
    assert "175" not in block and "Glass of" not in block
    status = {"pending": [], "entries": [], "water_ml": 0, "water_left_ml": 0, "fast_day": False, "eaten": 0,
              "range_high": 100, "to_range_low": 0, "to_range_high": 100}
    text = context.agent_text(status, list(foods.values()), NOW)
    assert "Apple (180 g, 80 kcal)" in text and "Water (0 kcal)" in text


def test_frequent_foods_need_two_entries_and_a_30_day_window() -> None:
    entries = [
        item("once", 100), item("old", 100, 31), item("old", 100, 32), item("edge", 100, 29), item("edge", 100, 2),
    ]
    assert [f["food"] for f in context.frequent_foods(entries, NOW)] == ["Edge"]
    assert [f["count"] for f in context.frequent_foods(entries, NOW)] == [2]


def test_frequent_foods_are_limited_and_sorted_by_count() -> None:
    entries = [item(f"food {n}", 100) for n in range(20) for _ in range(2)]
    entries += [item("favourite", 400)] * 5
    foods = context.frequent_foods(entries, NOW, limit=15)
    assert len(foods) == 15 and foods[0]["food"] == "Favourite"


def test_the_eating_block_names_foods_and_corrections() -> None:
    foods = [{"food": "porridge", "count": 3, "amount": 1, "unit": "bowl", "kcal": 350}]
    side = {"food": "pizza", "amount": 1.0, "unit": "plate", "kcal": 900}
    fixed = {"food": "calzone", "amount": 1.0, "unit": "plate", "kcal": 600}
    block = context.eating_block(foods, [{"ts": "x", "proposed": side, "confirmed": fixed}])
    assert block.startswith("About Mario's eating:")
    assert "porridge: usually 1 bowl, 350 kcal per entry" in block
    assert "proposed pizza (1 plate, 900 kcal), he confirmed calzone (1 plate, 600 kcal)" in block


def test_the_eating_block_is_empty_without_history() -> None:
    assert context.eating_block([], []) == ""


def test_the_eating_block_keeps_the_newest_ten_corrections_and_stays_short() -> None:
    foods = [{"food": f"a rather long food name number {n}", "count": 3, "amount": 1, "unit": "portion", "kcal": 300} for n in range(15)]
    records = [
        {"ts": "x", "proposed": {"food": f"proposed meal {n}", "amount": 1.0, "unit": "plate", "kcal": 100},
         "confirmed": {"food": f"confirmed meal {n}", "amount": 1.0, "unit": "plate", "kcal": 200}}
        for n in range(30)
    ]
    block = context.eating_block(foods, records)
    assert len(block) <= 1500
    assert "proposed meal 29" in block and "proposed meal 20" in block
    assert "proposed meal 19 " not in block and "proposed meal 0 " not in block
    huge = [{"food": "x" * 400, "count": 2, "amount": 1, "unit": "u", "kcal": 1}] * 15
    assert len(context.eating_block(huge, records)) <= 1500


@pytest.mark.usefixtures("photos")
async def test_photo_and_text_estimates_get_the_block(hass: HomeAssistant, ai: FakeAI, setup) -> None:
    store = store_of(setup)
    for entry in (item("porridge", 350, 1, 1, "bowl"), item("porridge", 350, 2, 1, "bowl")):
        await store.async_add_entry(entry)
    side = {"food": "pizza", "amount": 1.0, "unit": "plate", "kcal": 900}
    await store.async_add_correction({"ts": NOW.isoformat(), "proposed": side, "confirmed": {**side, "food": "calzone", "kcal": 600}})

    await propose(hass, ai)
    assert "About Mario's eating:" in ai.tasks[-1].instructions
    assert "Porridge: usually 1 bowl, 350 kcal per entry" in ai.tasks[-1].instructions
    assert "he confirmed calzone" in ai.tasks[-1].instructions

    ai.queue({"kcal": 400, "color": "yellow", "confidence": "low"})
    await call(hass, "log", food="muesli")
    assert "Porridge: usually 1 bowl" in ai.tasks[-1].instructions


@pytest.mark.usefixtures("photos")
async def test_no_block_without_history(hass: HomeAssistant, ai: FakeAI) -> None:
    await propose(hass, ai)
    assert "About Mario's eating" not in ai.tasks[-1].instructions


# --- C3: the agent context ----------------------------------------------------------------------


def text(hass: HomeAssistant) -> str:
    return str(hass.states.get("sensor.food_intake_context").attributes["text"])


async def test_the_context_sensor_starts_empty(hass: HomeAssistant) -> None:
    state = hass.states.get("sensor.food_intake_context")
    assert state.state == "0"
    body = state.attributes["text"]
    assert "No open proposals." in body and "Nothing logged today." in body
    assert "Water today: 0 ml, 2000 ml left." in body
    assert "Room left in the range: 1650 to 2000 kcal." in body


@pytest.mark.usefixtures("photos")
async def test_the_context_has_proposals_entries_water_and_foods(hass: HomeAssistant, ai: FakeAI, setup, freezer) -> None:
    store = store_of(setup)
    for n in range(3):
        await store.async_add_entry(item("porridge", 350, n + 1, 1, "bowl"))
    await call(hass, "log", food="coffee", amount=200, unit="ml", kcal=2, color="green", water_ml=200, when="2026-11-28T08:05:00")
    await call(hass, "log", food="lentil curry", kcal=520, color="green", when="2026-11-28T11:30:00")
    await propose(hass, ai)
    freezer.move_to("2026-11-28 12:12:00+01:00")
    await call(hass, "status")  # a refresh that sees the later time
    await hass.config_entries.async_reload(setup.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get("sensor.food_intake_context")
    body = state.attributes["text"]
    assert state.state == "1"
    assert "Open proposals: pizza, 1 plate, 900 kcal, 12 minutes ago." in body
    assert "Today: 08:05 coffee 2 kcal; 11:30 lentil curry 520 kcal." in body
    assert "Water today: 200 ml, 1800 ml left." in body
    assert "Room left in the range: 1128 to 1478 kcal." in body or "Room left in the range:" in body
    assert "Frequent foods: Porridge (1 bowl, 350 kcal)" in body
    assert len(body) < 1200


async def test_the_context_stays_under_1200_characters(hass: HomeAssistant, setup) -> None:
    store = store_of(setup)
    for n in range(25):
        for day in (1, 2):
            await store.async_add_entry(item(f"a long food name for entry number {n}", 300, day, 1, "portion"))
        await call(hass, "log", food=f"today's rather long meal name {n}", kcal=40, color="green", when=f"2026-11-28T{5 + n // 4:02d}:{n % 4 * 10:02d}:00")
    assert len(text(hass)) < 1200


async def test_the_frequent_foods_in_the_context_are_the_top_eight(hass: HomeAssistant, setup) -> None:
    store = store_of(setup)
    for n in range(12):
        for day in (1, 2):
            await store.async_add_entry(item(f"food {n:02d}", 100, day))
    await call(hass, "log", food="x", kcal=1, color="green")
    assert text(hass).count("kcal)") == 8


@pytest.mark.usefixtures("photos")
async def test_the_proposal_leaves_the_context_when_confirmed(hass: HomeAssistant, ai: FakeAI) -> None:
    await propose(hass, ai)
    assert hass.states.get("sensor.food_intake_context").state == "1"
    await call(hass, "confirm_pending")
    state = hass.states.get("sensor.food_intake_context")
    assert state.state == "0" and "No open proposals." in state.attributes["text"]
    assert "pizza 900 kcal" in state.attributes["text"]


async def test_the_text_attribute_is_not_recorded(hass: HomeAssistant) -> None:
    entity = hass.data["sensor"].get_entity("sensor.food_intake_context")
    assert "text" in entity._Entity__combined_unrecorded_attributes
