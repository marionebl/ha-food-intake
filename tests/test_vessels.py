"""Tests for the registry of Mario's own plates, glasses, cups and bowls."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.food_intake import vessels

from .conftest import FakeAI, call
from .test_context import store_of

pytestmark = pytest.mark.usefixtures("setup")

ID = "media-source://media_source/local/food_intake"
GOLD = "tall clear glass with a gold rim"


@pytest.fixture
def photos(setup: object, media_dir: Path) -> Path:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "before.jpg").write_bytes(b"\xff\xd8jpeg")
    return folder


def answer(
    food: str = "Glass of plain water", kcal: int = 0, unit: str = "glass", water: int = 250,
    vessel_id: str | None = None, new: tuple[str, str] | None = None, confidence: str = "high",
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "food": food, "kcal_total_plate": kcal, "fraction_eaten": 1.0, "kcal_eaten": kcal,
        "color": "green", "confidence": confidence, "water_ml": water, "unit": unit,
    }
    if vessel_id:
        data["vessel_id"] = vessel_id
    if new:
        data["new_vessel_type"], data["new_vessel_description"] = new
    return data


async def photo(hass: HomeAssistant, ai: FakeAI, **kw: Any) -> dict[str, Any]:
    ai.queue(answer(**kw))
    return (await call(hass, "log_photo", before=f"{ID}/before.jpg"))["pending"]


async def listed(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    return {v["id"]: v for v in (await call(hass, "list_vessels"))["vessels"]}


async def new_glass(hass: HomeAssistant, ai: FakeAI, description: str = GOLD, ml: int | None = 350) -> str:
    """A photo of a glass the registry does not know; confirmed with ml when given."""
    pending = await photo(hass, ai, new=("glass", description))
    vessel_id = pending["vessel_id"]
    if ml:
        await call(hass, "confirm_pending", amount=ml, unit="ml")
    return str(vessel_id)


@pytest.mark.usefixtures("photos")
async def test_a_new_vessel_is_registered_from_the_photo(hass: HomeAssistant, ai: FakeAI) -> None:
    pending = await photo(hass, ai, new=("glass", GOLD))
    registry = await listed(hass)
    assert list(registry) == [pending["vessel_id"]]
    vessel = registry[pending["vessel_id"]]
    assert (vessel["type"], vessel["description"], vessel["seen_count"]) == ("glass", GOLD, 1)
    assert vessel["photos"] == [f"{ID}/before.jpg"] and vessel["name"] is None
    assert vessel["volume_ml"] is None and vessel["empty_g"] is None
    assert {"vessel_id", "new_vessel_type", "new_vessel_description"} <= ai.fields(ai.tasks[-1])


@pytest.mark.usefixtures("photos")
async def test_a_low_confidence_new_vessel_is_not_created(hass: HomeAssistant, ai: FakeAI) -> None:
    pending = await photo(hass, ai, new=("glass", GOLD), confidence="low")
    assert pending["vessel_id"] is None
    assert await listed(hass) == {}
    pending = await photo(hass, ai, new=("glass", GOLD), confidence="medium")
    assert pending["vessel_id"] in await listed(hass)


@pytest.mark.usefixtures("photos")
async def test_a_vessel_the_ai_made_up_is_ignored(hass: HomeAssistant, ai: FakeAI) -> None:
    pending = await photo(hass, ai, vessel_id="nope")
    assert pending["vessel_id"] is None and await listed(hass) == {}


@pytest.mark.usefixtures("photos")
async def test_a_glass_seen_twice_and_corrected_learns_its_own_volume(hass: HomeAssistant, ai: FakeAI) -> None:
    first = await new_glass(hass, ai)
    pending = await photo(hass, ai, vessel_id=first)
    assert pending["vessel_id"] == first
    await call(hass, "confirm_pending", amount=350, unit="ml")
    other = await new_glass(hass, ai, "short green tumbler", ml=200)
    registry = await listed(hass)
    assert registry[first]["seen_count"] == 2
    assert registry[first]["volume_ml"] == {"value": 350, "source": "learned", "samples": 2}
    assert registry[other]["volume_ml"] == {"value": 200, "source": "learned", "samples": 1}
    # The vessel wins over the type, which is the median of all three corrections.
    assert (await photo(hass, ai, vessel_id=other))["water_ml"] == 200
    assert (await photo(hass, ai, vessel_id=first))["water_ml"] == 350


@pytest.mark.usefixtures("photos")
async def test_another_glass_keeps_the_type_fallback(hass: HomeAssistant, ai: FakeAI) -> None:
    first = await new_glass(hass, ai)
    await photo(hass, ai, vessel_id=first)
    await call(hass, "confirm_pending", amount=350, unit="ml")
    second = await photo(hass, ai, new=("glass", "short green tumbler"))
    assert second["vessel_id"] != first and second["water_ml"] == 350  # the type's size
    assert (await listed(hass))[second["vessel_id"]]["volume_ml"] is None


@pytest.mark.usefixtures("photos")
async def test_the_content_weight_and_portion_factor_are_learned(hass: HomeAssistant, ai: FakeAI) -> None:
    pending = await photo(hass, ai, food="pasta", kcal=650, unit="plate", water=0, new=("plate", "white plate, blue rim"))
    plate = pending["vessel_id"]
    await call(hass, "confirm_pending", kcal=325)
    await photo(hass, ai, food="rice", kcal=600, unit="plate", water=0, vessel_id=plate)
    await call(hass, "confirm_pending", kcal=400)
    assert (await listed(hass))[plate]["portion_factor"] is None  # two are not enough
    await photo(hass, ai, food="soup", kcal=500, unit="plate", water=0, vessel_id=plate)
    await call(hass, "confirm_pending", kcal=250)
    assert (await listed(hass))[plate]["portion_factor"] == {"value": 0.5, "source": "learned", "samples": 3}
    for grams in (300, 320, 310):
        await call(hass, "log", food="pasta", amount=grams, unit="g", kcal=400, color="yellow", vessel_id=plate)
    assert (await listed(hass))[plate]["content_g"] == {"value": 310, "source": "learned", "samples": 3}
    await photo(hass, ai, food="stew", kcal=500, unit="plate", water=0, vessel_id=plate)
    await call(hass, "confirm_pending", amount=0.45, unit="kg", kcal=500)
    assert (await listed(hass))[plate]["content_g"]["samples"] == 1  # the correction wins over the entries


@pytest.mark.usefixtures("photos")
async def test_explicit_values_win_and_reset_goes_back(hass: HomeAssistant, ai: FakeAI) -> None:
    vessel = await new_glass(hass, ai)
    await call(hass, "set_vessel", vessel_id=vessel, volume_ml=300, content_g=250, empty_g=520, portion_factor=0.9, name="Gold glass")
    item = (await listed(hass))[vessel]
    assert item["name"] == "Gold glass"
    assert item["volume_ml"] == {"value": 300, "source": "explicit", "samples": 1}
    assert item["empty_g"] == {"value": 520, "source": "explicit", "samples": 0}
    assert item["content_g"]["value"] == 250 and item["portion_factor"]["value"] == 0.9
    assert (await photo(hass, ai, vessel_id=vessel))["water_ml"] == 300
    await call(hass, "set_vessel", vessel_id=vessel, reset=["volume_ml", "name", "empty_g"])
    item = (await listed(hass))[vessel]
    assert item["volume_ml"]["value"] == 350 and item["name"] is None and item["empty_g"] is None


async def test_set_vessel_is_validated(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError):
        await call(hass, "set_vessel", vessel_id="nope", volume_ml=300)
    with pytest.raises(Exception):
        await call(hass, "set_vessel", vessel_id="nope", volume_ml=0)
    with pytest.raises(Exception):
        await call(hass, "set_vessel", vessel_id="nope", reset=["colour"])


@pytest.mark.usefixtures("photos")
async def test_nothing_to_set_is_refused(hass: HomeAssistant, ai: FakeAI) -> None:
    vessel = await new_glass(hass, ai, ml=None)
    with pytest.raises(ServiceValidationError):
        await call(hass, "set_vessel", vessel_id=vessel)


@pytest.mark.usefixtures("photos")
async def test_merging_moves_the_samples(hass: HomeAssistant, ai: FakeAI) -> None:
    first = await new_glass(hass, ai, ml=350)
    second = await new_glass(hass, ai, "the same glass, other light", ml=330)
    await call(hass, "set_vessel", vessel_id=first, name="Gold glass")
    await call(hass, "set_vessel", vessel_id=second, empty_g=410)
    result = await call(hass, "merge_vessels", source=second, target=first)
    registry = await listed(hass)
    assert list(registry) == [first] and result["vessel"]["id"] == first
    merged = registry[first]
    assert merged["seen_count"] == 2 and merged["name"] == "Gold glass"
    assert merged["volume_ml"] == {"value": 340, "source": "learned", "samples": 2}
    assert merged["empty_g"]["value"] == 410  # the source fills what the target lacks
    store = store_of(hass.config_entries.async_entries("food_intake")[0])
    assert {e["vessel_id"] for e in store.entries} == {first}
    assert {c["vessel_id"] for c in store.corrections} == {first}
    assert len(merged["photos"]) <= 3


async def test_merging_needs_two_known_vessels(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError):
        await call(hass, "merge_vessels", source="a", target="b")


@pytest.mark.usefixtures("photos")
async def test_water_in_a_known_vessel_needs_no_ai(hass: HomeAssistant, ai: FakeAI) -> None:
    vessel = await new_glass(hass, ai)
    await call(hass, "set_container", container="glass", ml=250)
    count = len(ai.tasks)
    entry = (await call(hass, "log", food="water", amount=2, unit="glass", vessel_id=vessel))["entry"]
    assert (entry["water_ml"], entry["vessel_id"]) == (700, vessel) and len(ai.tasks) == count


async def test_a_logged_vessel_must_exist(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError):
        await call(hass, "log", food="water", amount=1, unit="glass", kcal=0, color="green", vessel_id="nope")


@pytest.mark.usefixtures("photos")
async def test_entries_and_proposals_keep_the_vessel(hass: HomeAssistant, ai: FakeAI) -> None:
    pending = await photo(hass, ai, new=("glass", GOLD))
    status = await call(hass, "status")
    assert status["pending"][0]["vessel_id"] == pending["vessel_id"]
    entry = (await call(hass, "confirm_pending"))["entry"]
    assert entry["vessel_id"] == pending["vessel_id"]
    plain = (await call(hass, "log", food="apple", kcal=50, color="green"))["entry"]
    assert plain["vessel_id"] is None


@pytest.mark.usefixtures("photos")
async def test_the_prompt_lists_at_most_12_vessels_most_seen_first(hass: HomeAssistant, ai: FakeAI, setup: Any) -> None:
    store = store_of(setup)
    for n in range(14):
        store.vessels[f"v{n:02d}"] = {
            "id": f"v{n:02d}", "type": "cup", "description": "x" * 300 if n == 13 else f"cup number {n}",
            "first_seen": "2026-11-01T08:00:00+01:00", "last_seen": "2026-11-20T08:00:00+01:00",
            "seen_count": n + 1, "photos": [],
        }
    await photo(hass, ai, food="coffee", kcal=2, unit="cup")
    lines = [l for l in ai.tasks[-1].instructions.splitlines() if l.startswith("- v")]
    assert [l.split(":")[0] for l in lines] == [f"- v{n:02d}" for n in range(13, 1, -1)]
    assert all(len(l.split(": ", 1)[1]) <= 160 + len("cup, ") for l in lines)


@pytest.mark.usefixtures("photos")
async def test_the_prompt_has_no_registry_text_without_vessels(hass: HomeAssistant, ai: FakeAI) -> None:
    await photo(hass, ai, food="coffee", kcal=2, unit="cup")
    assert "Known vessels" not in ai.tasks[-1].instructions


@pytest.mark.usefixtures("photos")
async def test_the_context_lists_named_vessels(hass: HomeAssistant, ai: FakeAI) -> None:
    vessel = await new_glass(hass, ai)
    await call(hass, "set_vessel", vessel_id=vessel, name="Gold glass")
    body = hass.states.get("sensor.food_intake_context").attributes["text"]
    assert "Vessels: Gold glass 350 ml." in body


def test_the_use_order_is_vessel_then_type_then_default() -> None:
    vessel = {"volume_ml": {"value": 300}}
    assert vessels.pick_ml(vessel, {"glass": {"ml": 350}}, "glass") == 300
    assert vessels.pick_ml({"volume_ml": None}, {"glass": {"ml": 350}}, "glass") == 350
    assert vessels.pick_ml(None, {}, "glass") is None
