"""Tests for the containers Mario's drinks and plates come in."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.food_intake import containers

from .conftest import FakeAI, call
from .test_context import store_of

pytestmark = pytest.mark.usefixtures("setup")

ID = "media-source://media_source/local/food_intake"
LIST = "glass, cup, mug, bottle, bowl, plate, piece, slice, portion, g, ml"


@pytest.fixture
def photos(setup: object, media_dir: Path) -> Path:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "before.jpg").write_bytes(b"\xff\xd8jpeg")
    return folder


def answer(food: str, kcal: int, unit: str | None = None, water: int = 0, color: str = "green") -> dict[str, Any]:
    data: dict[str, Any] = {
        "food": food, "kcal_total_plate": kcal, "fraction_eaten": 1.0, "kcal_eaten": kcal,
        "color": color, "confidence": "high", "water_ml": water,
    }
    if unit:
        data["unit"] = unit
    return data


async def photo(hass: HomeAssistant, ai: FakeAI, **kw: Any) -> dict[str, Any]:
    ai.queue(answer(**kw))
    return await call(hass, "log_photo", before=f"{ID}/before.jpg")


async def known(hass: HomeAssistant) -> dict[str, Any]:
    return (await call(hass, "status"))["containers"]


async def cup(hass: HomeAssistant, ml: int, n: int = 1) -> None:
    for _ in range(n):
        await call(hass, "log", food="coffee", amount=1, unit="cup", kcal=2, color="green", water_ml=ml)


# --- learning ml -----------------------------------------------------------------------------


@pytest.mark.usefixtures("photos")
async def test_the_live_case_learns_a_glass_of_350(hass: HomeAssistant, ai: FakeAI) -> None:
    assert await known(hass) == {}
    await photo(hass, ai, food="Glass of plain water", kcal=0, unit="glass", water=250)
    entry = (await call(hass, "confirm_pending", amount=350, unit="ml"))["entry"]
    assert (entry["water_ml"], entry["kcal"]) == (350, 0)
    assert await known(hass) == {"glass": {"ml": 350, "source": "learned"}}


async def test_three_logged_cups_teach_a_cup(hass: HomeAssistant) -> None:
    await cup(hass, 200, 2)
    assert await known(hass) == {}
    await cup(hass, 200)
    assert await known(hass) == {"cup": {"ml": 200, "source": "learned"}}


async def test_the_median_of_the_logged_values_is_used(hass: HomeAssistant) -> None:
    for ml in (180, 400, 200, 220):
        await cup(hass, ml)
    assert (await known(hass))["cup"]["ml"] == 210


async def test_only_container_units_with_water_count(hass: HomeAssistant) -> None:
    for _ in range(3):
        await call(hass, "log", food="soup", amount=1, unit="portion", kcal=100, color="green", water_ml=300)
        await call(hass, "log", food="bread", amount=1, unit="cup", kcal=100, color="yellow")
    assert await known(hass) == {}


@pytest.mark.usefixtures("photos")
async def test_a_correction_wins_over_logged_entries(hass: HomeAssistant, ai: FakeAI) -> None:
    await cup(hass, 250, 3)
    await photo(hass, ai, food="tea", kcal=0, unit="cup", water=250)
    await call(hass, "confirm_pending", amount=300, unit="ml")
    assert (await known(hass))["cup"]["ml"] == 300


def test_learning_uses_the_newest_20_values() -> None:
    entries = [
        {"ts": f"2026-11-{day:02d}T08:00:00+01:00", "unit": "cup", "amount": 1.0, "water_ml": 100 if day <= 5 else 200}
        for day in range(1, 26)
    ]
    assert containers.learned_ml(entries, [])["cup"] == 200
    assert containers.canonical_unit("Glasses") == "glass" and containers.canonical_unit("cups ") == "cup"
    assert containers.canonical_unit("ml") == "ml"


# --- the plate factor -----------------------------------------------------------------------------


@pytest.mark.usefixtures("photos")
async def test_the_plate_factor_is_the_median_of_three_corrections(hass: HomeAssistant, ai: FakeAI) -> None:
    for food, proposed, confirmed in (("pasta", 650, 325), ("rice", 600, 400)):
        await photo(hass, ai, food=food, kcal=proposed, unit="plate", color="yellow")
        await call(hass, "confirm_pending", kcal=confirmed)
    assert await known(hass) == {}  # two are not enough
    await photo(hass, ai, food="stew", kcal=500, unit="plate", color="yellow")
    await call(hass, "confirm_pending", kcal=250)
    assert await known(hass) == {"plate": {"factor": 0.5, "source": "learned"}}


@pytest.mark.usefixtures("photos")
async def test_the_factor_is_clamped(hass: HomeAssistant, ai: FakeAI) -> None:
    for proposed, confirmed in ((100, 1000), (100, 900), (100, 800)):
        await photo(hass, ai, food="x", kcal=proposed, unit="plate", color="yellow")
        await call(hass, "confirm_pending", kcal=confirmed)
    assert (await known(hass))["plate"]["factor"] == 2.0
    for n in range(4):
        await photo(hass, ai, food="y", kcal=100, unit="plate", color="yellow")
        await call(hass, "confirm_pending", kcal=5)
    assert (await known(hass))["plate"]["factor"] == 0.3


def fix(unit: str, amount: float, kcal: int, new_unit: str | None = None, new_amount: float | None = None, new_kcal: int | None = None, **extra: Any) -> dict[str, Any]:
    return {
        "ts": "2026-11-28T11:00:00+01:00",
        "proposed": {"food": "x", "amount": amount, "unit": unit, "kcal": kcal},
        "confirmed": {
            "food": "x", "amount": new_amount if new_amount is not None else amount,
            "unit": new_unit or unit, "kcal": new_kcal if new_kcal is not None else kcal,
        },
        **extra,
    }


def test_only_real_food_corrections_count_for_a_factor() -> None:
    plate = lambda *c: containers.learned_factors(list(c))  # noqa: E731
    half = fix("plate", 1, 600, new_kcal=300)
    assert plate(half, half, half) == {"plate": 0.5}
    assert plate(half, half) == {}
    # No change, a zero on either side, another unit, a drink and a volume do not count.
    for other in (
        fix("plate", 1, 600), fix("plate", 1, 0, new_kcal=0), fix("plate", 1, 600, new_kcal=0),
        fix("plate", 1, 600, new_unit="bowl", new_kcal=300), fix("plate", 1, 600, new_kcal=300, drink=True),
        fix("plate", 1, 250, new_unit="ml", new_amount=350, new_kcal=0),
    ):
        assert plate(half, half, other) == {}, other
    assert plate(half, half, fix("plate", 1, 600, new_amount=0.5, new_kcal=300)) == {"plate": 0.5}


@pytest.mark.usefixtures("photos")
async def test_a_correction_of_a_drink_with_water_is_not_a_plate_sample(hass: HomeAssistant, ai: FakeAI) -> None:
    for _ in range(3):
        await photo(hass, ai, food="milky tea", kcal=100, unit="plate", water=250)
        await call(hass, "confirm_pending", kcal=50)
    assert "plate" not in await known(hass)


async def test_a_legacy_drink_on_a_plate_teaches_the_glass_not_the_plate(hass: HomeAssistant, setup: Any) -> None:
    store = store_of(setup)
    await store.async_add_correction(fix("plate", 1, 0, new_unit="ml", new_amount=350, new_kcal=0))
    for _ in range(2):
        await store.async_add_correction(fix("plate", 1, 650, new_kcal=325))
    assert await known(hass) == {"glass": {"ml": 350, "source": "learned"}}


async def test_corrections_can_be_listed_and_forgotten(hass: HomeAssistant, setup: Any) -> None:
    store = store_of(setup)
    for n in range(3):
        await store.async_add_correction({**fix("plate", 1, 600, new_kcal=300), "ts": f"2026-11-2{n}T11:00:00+01:00"})
    listed = (await call(hass, "list_corrections"))["corrections"]
    assert [c["index"] for c in listed] == [2, 1, 0]  # newest first
    assert set(listed[0]) == {"index", "ts", "kind", "proposed", "confirmed", "vessel_id"}
    assert await call(hass, "forget_correction", index=0) == {"removed": 1}
    assert await call(hass, "forget_correction", ts="2026-11-22T11:00:00+01:00") == {"removed": 1}
    assert [c["ts"] for c in store.corrections] == ["2026-11-21T11:00:00+01:00"]
    for data in ({"index": 5}, {"ts": "nope"}, {}, {"index": 0, "ts": "x"}):
        with pytest.raises(ServiceValidationError):
            await call(hass, "forget_correction", **data)


async def test_reset_learned_drops_the_learned_samples_of_one_container(hass: HomeAssistant, freezer: Any) -> None:
    await cup(hass, 200, 3)
    await call(hass, "log", food="tea", amount=1, unit="glass", kcal=0, color="green", water_ml=250)
    await call(hass, "set_container", container="mug", ml=400)
    await call(hass, "set_container", container="cup", reset="learned")
    assert "cup" not in await known(hass)
    assert (await known(hass))["mug"]["ml"] == 400
    freezer.tick(timedelta(hours=1))
    await cup(hass, 300, 3)
    assert (await known(hass))["cup"] == {"ml": 300, "source": "learned"}


async def test_reset_learned_keeps_an_explicit_size(hass: HomeAssistant) -> None:
    await call(hass, "set_container", container="cup", ml=300)
    await call(hass, "set_container", container="cup", reset="learned")
    assert (await known(hass))["cup"] == {"ml": 300, "source": "explicit"}
    with pytest.raises(Exception):
        await call(hass, "set_container", container="cup", reset="forever")


# --- explicit settings --------------------------------------------------------------------------------


async def test_set_container_wins_and_reset_clears(hass: HomeAssistant) -> None:
    await cup(hass, 200, 3)
    await call(hass, "set_container", container="cup", ml=300)
    assert (await known(hass))["cup"] == {"ml": 300, "source": "explicit"}
    await call(hass, "set_container", container="cup", reset=True)
    assert (await known(hass))["cup"] == {"ml": 200, "source": "learned"}
    await call(hass, "set_container", container="glass", ml=350)
    await call(hass, "set_container", container="glass", reset=True)
    assert "glass" not in await known(hass)


async def test_a_plate_factor_can_be_set(hass: HomeAssistant) -> None:
    await call(hass, "set_container", container="plate", factor=0.8)
    assert (await known(hass))["plate"] == {"factor": 0.8, "source": "explicit"}


async def test_set_container_is_validated(hass: HomeAssistant) -> None:
    for data in ({"container": "glass"}, {"container": "plate", "ml": 300}, {"container": "glass", "factor": 1.0}):
        with pytest.raises(ServiceValidationError):
            await call(hass, "set_container", **data)
    with pytest.raises(Exception):
        await call(hass, "set_container", container="spoon", ml=10)
    with pytest.raises(Exception):
        await call(hass, "set_container", container="glass", ml=0)


async def test_settings_persist(hass: HomeAssistant, setup, hass_storage: dict) -> None:
    await call(hass, "set_container", container="mug", ml=400)
    await hass.config_entries.async_reload(setup.entry_id)
    await hass.async_block_till_done()
    assert (await known(hass))["mug"] == {"ml": 400, "source": "explicit"}


# --- use --------------------------------------------------------------------------------------------------


async def test_two_glasses_of_water_are_700_ml_without_the_ai(hass: HomeAssistant, ai: FakeAI) -> None:
    await call(hass, "set_container", container="glass", ml=350)
    for unit in ("glass", "glasses"):
        entry = (await call(hass, "log", food="water", amount=2, unit=unit))["entry"]
        assert (entry["water_ml"], entry["kcal"], entry["color"]) == (700, 0, "green")
    assert ai.tasks == []


async def test_an_unknown_glass_still_goes_to_the_ai(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({"kcal": 0, "color": "green", "confidence": "high", "water_ml": 250, "unit": "glass"})
    assert (await call(hass, "log", food="water", amount=1, unit="glass"))["entry"]["water_ml"] == 250
    assert len(ai.tasks) == 1


async def test_a_container_size_replaces_the_ai_water_of_a_drink(hass: HomeAssistant, ai: FakeAI) -> None:
    await call(hass, "set_container", container="cup", ml=220)
    ai.queue({"kcal": 120, "color": "yellow", "confidence": "high", "water_ml": 200, "unit": "cup"})
    entry = (await call(hass, "log", food="latte"))["entry"]
    assert (entry["unit"], entry["water_ml"], entry["kcal"]) == ("cup", 220, 120)


async def test_explicit_water_beats_the_container(hass: HomeAssistant) -> None:
    await call(hass, "set_container", container="cup", ml=220)
    entry = (await call(hass, "log", food="tea", amount=2, unit="cup", kcal=0, color="green", water_ml=100))["entry"]
    assert entry["water_ml"] == 100
    entry = (await call(hass, "log", food="tea", amount=2, unit="cup", kcal=0, color="green"))["entry"]
    assert entry["water_ml"] == 440


async def test_food_in_a_bowl_gets_no_container_water(hass: HomeAssistant, ai: FakeAI) -> None:
    await call(hass, "set_container", container="bowl", ml=300)
    entry = (await call(hass, "log", food="pasta", amount=1, unit="bowl", kcal=500, color="yellow"))["entry"]
    assert entry["water_ml"] == 0
    ai.queue({"kcal": 90, "color": "green", "confidence": "high", "water_ml": 250, "unit": "bowl"})
    assert (await call(hass, "log", food="soup", amount=2, unit="bowl"))["entry"]["water_ml"] == 600


@pytest.mark.usefixtures("photos")
async def test_a_photo_proposal_uses_the_container(hass: HomeAssistant, ai: FakeAI) -> None:
    await call(hass, "set_container", container="glass", ml=350)
    pending = (await photo(hass, ai, food="Glass of plain water", kcal=0, unit="glass", water=250))["pending"]
    assert (pending["unit"], pending["water_ml"]) == ("glass", 350)


@pytest.mark.usefixtures("photos")
async def test_a_drink_never_stays_on_a_plate(hass: HomeAssistant, ai: FakeAI) -> None:
    pending = (await photo(hass, ai, food="Glass of plain water", kcal=0, unit="plate", water=250))["pending"]
    assert pending["unit"] == "glass"


async def test_an_unknown_ai_unit_is_ignored(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({"kcal": 100, "color": "green", "confidence": "high", "water_ml": 0, "unit": "barrel"})
    assert (await call(hass, "log", food="stew"))["entry"]["unit"] == "portion"


async def test_a_given_unit_is_not_replaced(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({"kcal": 100, "color": "green", "confidence": "high", "water_ml": 0, "unit": "cup"})
    assert (await call(hass, "log", food="stew", unit="bowl"))["entry"]["unit"] == "bowl"


# --- the AI side ---------------------------------------------------------------------------------------------------


@pytest.mark.usefixtures("photos")
async def test_the_estimates_ask_for_a_container_unit_and_know_the_sizes(hass: HomeAssistant, ai: FakeAI) -> None:
    await call(hass, "set_container", container="glass", ml=350)
    await call(hass, "set_container", container="plate", factor=0.8)
    await cup(hass, 200, 3)
    sentence = "His glass holds about 350 ml; his cup about 200 ml; his plates hold about 0.8 of a standard portion."

    await photo(hass, ai, food="x", kcal=1)
    ai.queue({"kcal": 1, "color": "green", "confidence": "low"})
    await call(hass, "log", food="muesli")

    for task in ai.tasks[-2:]:
        assert "unit" in ai.fields(task) and LIST in task.instructions
        assert "Drinks never go on a plate" in task.instructions
        assert sentence in task.instructions


async def test_no_container_sentence_without_known_sizes(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({"kcal": 1, "color": "green", "confidence": "low"})
    await call(hass, "log", food="muesli")
    assert "His " not in ai.tasks[-1].instructions


async def test_the_context_lists_the_containers(hass: HomeAssistant) -> None:
    await call(hass, "set_container", container="glass", ml=350)
    await call(hass, "set_container", container="plate", factor=0.8)
    body = hass.states.get("sensor.food_intake_context").attributes["text"]
    assert "Containers: glass 350 ml, plate 0.8 of a standard portion." in body


# --- clarifications ------------------------------------------------------------------------------------------


async def eggs(hass: HomeAssistant, ai: FakeAI, **confirm: Any) -> dict[str, Any]:
    ai.queue({**answer("Five hard-boiled eggs", 390, "plate", color="yellow"), "food_key": "egg"})
    await call(hass, "log_photo", before=f"{ID}/before.jpg")
    return (await call(hass, "confirm_pending", **confirm))["entry"]  # type: ignore[index]


@pytest.mark.usefixtures("photos")
async def test_a_change_of_food_key_is_a_clarification_not_a_correction(hass: HomeAssistant, ai: FakeAI, setup: Any) -> None:
    entry = await eggs(hass, ai, food="Egg whites", kcal=70)
    assert entry["food_key"] != "egg"
    (record,) = store_of(setup).corrections
    assert record["kind"] == "clarification"
    # It never teaches a plate factor, however often it happens.
    for _ in range(3):
        await eggs(hass, ai, food="Egg whites", kcal=70)
    assert "plate" not in await known(hass)
    listed = (await call(hass, "list_corrections"))["corrections"]
    assert {c["kind"] for c in listed} == {"clarification"}
    assert await call(hass, "forget_correction", index=0) == {"removed": 1}


@pytest.mark.usefixtures("photos")
async def test_a_same_food_change_stays_a_correction(hass: HomeAssistant, ai: FakeAI, setup: Any) -> None:
    await eggs(hass, ai, kcal=200)
    await eggs(hass, ai, amount=0.5)  # only half of them
    kinds = [c["kind"] for c in store_of(setup).corrections]
    assert kinds == ["correction", "correction"]
    await eggs(hass, ai, kcal=200)
    assert (await known(hass))["plate"]["source"] == "learned"  # three real corrections


@pytest.mark.usefixtures("photos")
async def test_a_clarification_is_not_in_the_estimator_block(hass: HomeAssistant, ai: FakeAI) -> None:
    await eggs(hass, ai, food="Egg whites", kcal=70)
    ai.queue({"kcal": 1, "color": "green", "confidence": "low"})
    await call(hass, "log", food="muesli")
    assert "Earlier corrections" not in ai.tasks[-1].instructions


def test_clarifications_are_ignored_by_all_learning() -> None:
    from custom_components.food_intake import context, vessels

    half = {**fix("plate", 1, 600, new_kcal=300), "vessel_id": "v1"}
    clar = {**half, "kind": "clarification"}
    assert containers.learned_factors([half, half, half]) == {"plate": 0.5}
    assert containers.learned_factors([half, half, clar]) == {}
    drink = {**fix("glass", 1, 0, new_unit="ml", new_amount=350, new_kcal=0), "kind": "clarification"}
    assert containers.learned_ml([], [drink]) == {}
    assert vessels.learned("v1", [], [half, half, clar]) == {}
    assert vessels.learned("v1", [], [half, half, half])["portion_factor"][0] == 0.5
    assert context.eating_block([], [clar]) == ""
