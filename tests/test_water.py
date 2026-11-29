"""Tests for water intake through the normal logging flows."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.food_intake import feedback
from custom_components.food_intake.openfoodfacts import parse_product
from custom_components.food_intake.storage import FoodIntakeStore, make_entry

from .conftest import FakeAI, call, local
from .test_days_log import rollover, summary

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text())


def state(hass: HomeAssistant, key: str = "water_today"):
    return hass.states.get(f"sensor.food_intake_{key}")


# --- storage -------------------------------------------------------------


def test_new_entries_default_to_no_water() -> None:
    assert make_entry(food="soup", kcal=1, color="green", source="manual")["water_ml"] == 0
    assert make_entry(food="tea", kcal=1, color="green", source="manual", water_ml=200)["water_ml"] == 200


async def test_stored_entries_and_rows_without_the_key_read_as_zero(hass: HomeAssistant, hass_storage: dict) -> None:
    old = {"id": "a", "ts": "2026-11-20T12:00:00+01:00", "food": "soup", "amount": 1.0, "unit": "portion",
           "kcal": 300, "color": "green", "source": "manual", "recipe_id": None, "confidence": None,
           "note": None, "photos": []}
    hass_storage["food_intake"] = {
        "version": 1, "key": "food_intake",
        "data": {"entries": [old], "days_log": {"2026-11-20": {"date": "2026-11-20", "eaten": 300}}},
    }
    store = FoodIntakeStore(hass)
    await store.async_load()
    assert store.entries[0]["water_ml"] == 0
    assert store.days_log["2026-11-20"]["water_ml"] == 0


# --- AI estimate -----------------------------------------------------------


@pytest.mark.usefixtures("setup")
async def test_a_glass_of_water_is_estimated_by_the_ai(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({"kcal": 0, "color": "green", "confidence": "high", "water_ml": 250})
    resp = await call(hass, "log", food="water", amount=1, unit="glass")

    entry = resp["entry"]
    assert (entry["kcal"], entry["color"], entry["water_ml"]) == (0, "green", 250)
    assert "water_ml" in ai.fields(ai.tasks[0])
    assert resp["speech"] == "Logged: water, 1 glass. 0.2 litres of water today, about 1.8 litres to go."
    assert resp["today"]["water_ml"] == 250


@pytest.mark.usefixtures("setup")
async def test_a_cappuccino_has_kcal_and_water(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({"kcal": 120, "color": "yellow", "confidence": "medium", "water_ml": 200})
    resp = await call(hass, "log", food="a cappuccino")

    assert (resp["entry"]["kcal"], resp["entry"]["water_ml"]) == (120, 200)
    assert resp["speech"].startswith("Logged: a cappuccino, 120 kilocalories. 1,780 kilocalories left today. ")
    assert resp["speech"].endswith(" 0.2 litres of water today.")


@pytest.mark.usefixtures("setup")
async def test_a_missing_water_estimate_counts_as_zero(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({"kcal": 700, "color": "yellow", "confidence": "low"})
    resp = await call(hass, "log", food="pasta")
    assert resp["entry"]["water_ml"] == 0
    assert "water today" not in resp["speech"]


@pytest.mark.usefixtures("setup")
async def test_given_water_ml_wins_over_the_ai_estimate(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({"kcal": 120, "color": "yellow", "confidence": "medium", "water_ml": 200})
    resp = await call(hass, "log", food="cappuccino", water_ml=150)
    assert resp["entry"]["water_ml"] == 150
    assert resp["entry"]["kcal"] == 120


@pytest.mark.usefixtures("setup")
async def test_explicit_kcal_and_color_need_no_ai_and_no_water(hass: HomeAssistant, ai: FakeAI) -> None:
    resp = await call(hass, "log", food="lentil curry", kcal=520, color="green")
    assert resp["entry"]["water_ml"] == 0
    assert ai.tasks == []
    resp = await call(hass, "log", food="juice", kcal=90, color="yellow", water_ml=200)
    assert resp["entry"]["water_ml"] == 200
    assert ai.tasks == []


@pytest.mark.usefixtures("setup")
async def test_photo_estimate_can_carry_water(hass: HomeAssistant, ai: FakeAI, media_dir: Path) -> None:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "p.jpg").write_bytes(b"\xff\xd8jpeg")
    ai.queue({"food": "soup", "kcal_total_plate": 200, "fraction_eaten": 1, "kcal_eaten": 200,
              "color": "green", "confidence": "medium", "water_ml": 300})
    resp = await call(hass, "log_photo", confirm=True, before="media-source://media_source/local/food_intake/p.jpg")
    assert resp["entry"]["water_ml"] == 300
    assert "water_ml" in ai.fields(ai.tasks[0])


# --- deterministic plain water ---------------------------------------------


@pytest.mark.usefixtures("setup")
@pytest.mark.parametrize(
    ("food", "amount", "unit", "word", "ml"),
    [("water", 500, "ml", "millilitres", 500), ("Water", 1.5, "l", "litres", 1500),
     ("sparkling water", 330, "ml", "millilitres", 330), ("Wasser", 0.5, "L", "litres", 500),
     ("  mineral water ", 750, "ML", "millilitres", 750)],
)
async def test_plain_water_in_ml_or_l_needs_no_ai(
    hass: HomeAssistant, ai: FakeAI, food: str, amount: float, unit: str, word: str, ml: int
) -> None:
    resp = await call(hass, "log", food=food, amount=amount, unit=unit)

    entry = resp["entry"]
    assert (entry["kcal"], entry["color"], entry["water_ml"], entry["confidence"]) == (0, "green", ml, None)
    assert ai.tasks == []
    assert resp["speech"].startswith(f"Logged: {food}, {amount:g} {word}. {ml / 1000:.1f} litres of water today")


@pytest.mark.usefixtures("setup")
async def test_water_with_other_words_or_units_goes_to_the_ai(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({"kcal": 90, "color": "yellow", "confidence": "medium", "water_ml": 300},
             {"kcal": 0, "color": "green", "confidence": "high", "water_ml": 250})
    await call(hass, "log", food="coconut water", amount=300, unit="ml")
    await call(hass, "log", food="water", amount=1, unit="bottle")
    assert len(ai.tasks) == 2


@pytest.mark.usefixtures("setup")
async def test_the_water_total_adds_up_and_the_speech_says_so(hass: HomeAssistant, ai: FakeAI) -> None:
    await call(hass, "log", food="water", amount=500, unit="ml")
    resp = await call(hass, "log", food="water", amount=700, unit="ml")
    assert resp["speech"] == "Logged: water, 700 millilitres. 1.2 litres of water today, about 0.8 litres to go."
    assert resp["today"]["water_ml"] == 1200


@pytest.mark.usefixtures("setup")
async def test_given_kcal_and_color_still_win_for_water(hass: HomeAssistant) -> None:
    entry = (await call(hass, "log", food="water", amount=250, unit="ml", kcal=5, color="yellow"))["entry"]
    assert (entry["kcal"], entry["color"], entry["water_ml"]) == (5, "yellow", 250)


# --- Open Food Facts ----------------------------------------------------------


def test_parse_product_flags_beverages() -> None:
    assert parse_product(fixture("off_beverage.json"))["beverage"] is True
    assert parse_product(fixture("off_spread.json"))["beverage"] is False
    assert parse_product({"status": 1, "product": {"product_name": "x"}})["beverage"] is False


def _off(aioclient_mock, name: str) -> str:
    body = fixture(name)
    aioclient_mock.get(f"https://world.openfoodfacts.org/api/v2/product/{body['code']}", json=body)
    return body["code"]


@pytest.mark.usefixtures("setup")
async def test_beverage_by_code_in_ml_counts_as_water(hass: HomeAssistant, aioclient_mock) -> None:
    code = _off(aioclient_mock, "off_beverage.json")
    entry = (await call(hass, "log", code=code, amount=330, unit="ml"))["entry"]
    assert (entry["water_ml"], entry["kcal"]) == (330, 139)


@pytest.mark.usefixtures("setup")
async def test_beverage_portion_resolves_through_the_serving(hass: HomeAssistant, aioclient_mock) -> None:
    code = _off(aioclient_mock, "off_beverage.json")
    entry = (await call(hass, "log", code=code, amount=2, unit="portion"))["entry"]
    assert entry["water_ml"] == 660


@pytest.mark.usefixtures("setup")
async def test_beverage_by_the_pack(hass: HomeAssistant, aioclient_mock) -> None:
    code = _off(aioclient_mock, "off_beverage.json")
    entry = (await call(hass, "log", code=code, amount=0.5, unit="pack"))["entry"]
    assert entry["water_ml"] == 750


@pytest.mark.usefixtures("setup")
async def test_beverage_in_grams_does_not_count(hass: HomeAssistant, aioclient_mock) -> None:
    code = _off(aioclient_mock, "off_beverage.json")
    assert (await call(hass, "log", code=code, amount=200, unit="g"))["entry"]["water_ml"] == 0


@pytest.mark.usefixtures("setup")
async def test_a_spread_has_no_water(hass: HomeAssistant, aioclient_mock) -> None:
    code = _off(aioclient_mock, "off_spread.json")
    entry = (await call(hass, "log", code=code, amount=30, unit="g"))["entry"]
    assert (entry["water_ml"], entry["kcal"]) == (0, 162)


@pytest.mark.usefixtures("setup")
async def test_a_cached_product_without_the_flag_has_no_water(hass: HomeAssistant, setup, aioclient_mock) -> None:
    await setup.runtime_data.manager.store.async_set_product(
        "5449000000996", {"name": "Cola", "kcal_100g": 42, "serving_g": None, "pack": None, "liquid": True}
    )
    entry = (await call(hass, "log", code="5449000000996", amount=330, unit="ml"))["entry"]
    assert entry["water_ml"] == 0


# --- update, list, status ------------------------------------------------------


@pytest.mark.usefixtures("setup")
async def test_update_entry_changes_water(hass: HomeAssistant) -> None:
    entry = (await call(hass, "log", food="tea", kcal=0, color="green"))["entry"]
    today = await call(hass, "update_entry", entry_id=entry["id"], water_ml=300)
    assert today["water_ml"] == 300
    assert state(hass).state == "300"


@pytest.mark.usefixtures("setup")
async def test_list_entries_carries_water_per_entry_and_day(hass: HomeAssistant) -> None:
    await call(hass, "log", food="water", amount=500, unit="ml", when="2026-11-27T10:00:00")
    await call(hass, "log", food="water", amount=250, unit="ml", when="2026-11-28T10:00:00")
    await call(hass, "log", food="bread", kcal=200, color="yellow", when="2026-11-28T11:00:00")

    resp = await call(hass, "list_entries", start="2026-11-27", end="2026-11-28")

    assert [(e["food"], e["water_ml"]) for e in resp["entries"]] == [("water", 500), ("water", 250), ("bread", 0)]
    assert (resp["days"]["2026-11-27"]["water_ml"], resp["days"]["2026-11-28"]["water_ml"]) == (500, 250)


@pytest.mark.usefixtures("setup")
async def test_status_and_its_speech(hass: HomeAssistant) -> None:
    status = await call(hass, "status")
    assert status["water_ml"] == 0
    assert "water" not in status["speech"]

    await call(hass, "log", food="water", amount=1250, unit="ml")
    status = await call(hass, "status")
    assert status["water_ml"] == 1250
    assert "water" not in status["speech"]


# --- sensor --------------------------------------------------------------------


@pytest.mark.usefixtures("setup")
async def test_water_sensor_sums_the_day(hass: HomeAssistant) -> None:
    assert state(hass).state == "0"
    await call(hass, "log", food="water", amount=500, unit="ml")
    entry = (await call(hass, "log", food="water", amount=250, unit="ml"))["entry"]

    sensor = state(hass)
    assert sensor.state == "750"
    assert sensor.attributes["unit_of_measurement"] == "mL"
    assert sensor.attributes["device_class"] == "volume"
    assert sensor.attributes["state_class"] == "total"
    assert sensor.attributes["friendly_name"] == "Food Intake Water today"
    assert sensor.attributes["last_reset"].startswith("2026-11-28T03:00:00")

    await call(hass, "delete_entry", entry_id=entry["id"])
    assert state(hass).state == "500"


@pytest.mark.usefixtures("setup")
async def test_water_sensor_resets_at_the_day_boundary(hass: HomeAssistant, freezer) -> None:
    await call(hass, "log", food="water", amount=500, unit="ml")
    freezer.move_to("2026-11-29 04:00:06+01:00")
    async_fire_time_changed(hass, local(2026, 11, 29, 4, 0, 6))
    await hass.async_block_till_done()
    assert state(hass).state == "0"
    assert state(hass).attributes["last_reset"].startswith("2026-11-29T03:00:00")


# --- daily log -------------------------------------------------------------------


@pytest.mark.usefixtures("setup")
async def test_daily_rows_carry_water(hass: HomeAssistant, freezer) -> None:
    await call(hass, "log", food="water", amount=500, unit="ml", when="2026-11-28T09:00:00")
    await call(hass, "log", food="water", amount=250, unit="ml", when="2026-11-28T15:00:00")
    await rollover(hass, freezer)
    await call(hass, "log", food="water", amount=100, unit="ml")

    days = await summary(hass, "2026-11-28", "2026-11-29")

    assert days["2026-11-28"]["water_ml"] == 750 and days["2026-11-28"]["final"] is True
    assert days["2026-11-29"]["water_ml"] == 100 and days["2026-11-29"]["final"] is False


@pytest.mark.usefixtures("setup")
async def test_a_correction_updates_the_water_of_a_stored_row(hass: HomeAssistant, freezer) -> None:
    entry = (await call(hass, "log", food="tea", kcal=0, color="green", when="2026-11-28T09:00:00"))["entry"]
    await rollover(hass, freezer)
    await call(hass, "update_entry", entry_id=entry["id"], water_ml=400)
    assert (await summary(hass, "2026-11-28", "2026-11-28"))["2026-11-28"]["water_ml"] == 400


# --- feedback texts ----------------------------------------------------------------


def _status(water: int = 0, eaten: int = 0) -> dict[str, Any]:
    return {
        "budget": 1900, "range_low": 1650, "range_high": 2000, "range_position": "below", "fast_day": False,
        "to_range_low": 1650 - eaten, "to_range_high": 2000 - eaten, "eaten": eaten, "remaining": 1900 - eaten,
        "colors": {"green": eaten, "yellow": 0, "orange": 0}, "suggestions": [], "activity_bonus": 0,
        "target_reached": False, "water_ml": water,
    }


def test_plain_water_speech_skips_the_kcal_lines() -> None:
    entry = {"food": "water", "kcal": 0, "color": "green", "id": "w", "amount": 1, "unit": "glass", "water_ml": 250}
    assert feedback.log_speech(entry, _status(1200)) == (
        "Logged: water, 1 glass. 1.2 litres of water today, about 0.8 litres to go."
    )


def test_plain_water_speech_on_a_fast_day_is_the_same() -> None:
    entry = {"food": "water", "kcal": 0, "color": "green", "id": "w", "amount": 1, "unit": "glass", "water_ml": 250}
    assert feedback.log_speech(entry, {**_status(250), "fast_day": True}) == (
        "Logged: water, 1 glass. 0.2 litres of water today, about 1.8 litres to go."
    )


def test_a_drink_with_kcal_adds_the_water_line_last() -> None:
    entry = {"food": "latte", "kcal": 150, "color": "yellow", "id": "l", "amount": 1, "unit": "cup", "water_ml": 250}
    text = feedback.log_speech(entry, _status(250, eaten=150))
    assert text.startswith("Logged: latte, 150 kilocalories. 1,750 kilocalories left today. ")
    assert text.endswith(" 0.2 litres of water today.")


def test_entries_without_water_keep_their_text() -> None:
    entry = {"food": "soup", "kcal": 300, "color": "yellow", "id": "s"}
    assert "water" not in feedback.log_speech(entry, _status(0, eaten=300))
    assert "water" not in feedback.status_speech({**_status(0, eaten=300)})


@pytest.mark.parametrize("eaten", [0, 300])
def test_status_speech_never_has_a_water_line(eaten: int) -> None:
    assert "water" not in feedback.status_speech(_status(2300, eaten))
    assert "water" not in feedback.status_speech(_status(0, eaten))


# --- spoken units in the speech --------------------------------------------------


@pytest.mark.usefixtures("setup")
async def test_the_entrys_own_unit_is_spoken(hass: HomeAssistant, aioclient_mock) -> None:
    code = _off(aioclient_mock, "off_spread.json")
    assert (await call(hass, "log", code=code, amount=15, unit="g"))["speech"].startswith(
        "Logged: Ferrero Nutella, 15 grams, 81 kilocalories (Open Food Facts)."
    )
    assert (await call(hass, "log", code=code, amount=1, unit="g"))["speech"].startswith(
        "Logged: Ferrero Nutella, 1 gram, 5 kilocalories (Open Food Facts)."
    )


@pytest.mark.usefixtures("setup")
async def test_one_of_a_unit_is_singular(hass: HomeAssistant) -> None:
    assert (await call(hass, "log", food="water", amount=1, unit="ml"))["speech"] == (
        "Logged: water, 1 millilitre. 0.0 litres of water today, about 2.0 litres to go."
    )
    resp = await call(hass, "log", food="mint", kcal=1, color="green")
    assert resp["speech"].startswith("Logged: mint, 1 kilocalorie. 1,899 kilocalories left today. ")


@pytest.mark.usefixtures("setup")
async def test_a_litre_is_singular_in_the_water_line(hass: HomeAssistant) -> None:
    await call(hass, "log", food="water", amount=1, unit="l")
    assert (await call(hass, "log", food="tea", amount=1, unit="cup", kcal=1, color="green", water_ml=1))[
        "speech"
    ].startswith("Logged: tea, 1 cup. 1.0 litre of water today")
