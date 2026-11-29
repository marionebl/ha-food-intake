"""Tests for kitchen-scale photos: empty dishes and food on a scale."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from .conftest import FakeAI, call

pytestmark = pytest.mark.usefixtures("setup")

ID = "media-source://media_source/local/food_intake"
PLATE = ("plate", "white plate, blue rim")


@pytest.fixture
def photos(setup: object, media_dir: Path) -> Path:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "before.jpg").write_bytes(b"\xff\xd8jpeg")
    return folder


def answer(
    scene: str = "food", reading: float | None = None, food: str = "pasta", kcal: int = 650,
    per100: float | None = None, dish: float | None = None, vessel_id: str | None = None,
    new: tuple[str, str] | None = None, confidence: str = "high", scale_confidence: str = "high",
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "food": food, "kcal_total_plate": kcal, "fraction_eaten": 1.0, "kcal_eaten": kcal,
        "color": "yellow", "confidence": confidence, "water_ml": 0, "unit": "plate", "scene": scene,
        "scale_confidence": scale_confidence,
    }
    for key, value in (("scale_reading_g", reading), ("kcal_per_100g", per100), ("empty_dish_g", dish), ("vessel_id", vessel_id)):
        if value is not None:
            data[key] = value
    if new:
        data["new_vessel_type"], data["new_vessel_description"] = new
    return data


async def photo(hass: HomeAssistant, ai: FakeAI, **kw: Any) -> dict[str, Any]:
    ai.queue(answer(**kw))
    return await call(hass, "log_photo", before=f"{ID}/before.jpg")


async def vessels(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    return {v["id"]: v for v in (await call(hass, "list_vessels"))["vessels"]}


async def empty_plate(hass: HomeAssistant, ai: FakeAI, reading: float = 520) -> dict[str, Any]:
    return (await photo(hass, ai, scene="empty_vessel_on_scale", reading=reading, food="Empty plate", kcal=0, new=PLATE))


async def plate_with_weight(hass: HomeAssistant, ai: FakeAI, empty: int = 520) -> str:
    vessel_id = (await empty_plate(hass, ai, empty))["pending"]["vessel_id"]
    await call(hass, "confirm_pending")
    return str(vessel_id)


@pytest.mark.usefixtures("photos")
async def test_an_empty_plate_gives_a_weight_proposal_and_yes_stores_it(hass: HomeAssistant, ai: FakeAI) -> None:
    result = await empty_plate(hass, ai)
    pending = result["pending"]
    assert (pending["kind"], pending["empty_g"]) == ("vessel_weight", 520)
    assert result["speech"] == (
        "This is your white plate, blue rim, empty, 520 grams on the scale. Shall I save that as its weight?"
    )
    vessel_id = pending["vessel_id"]
    assert (await vessels(hass))[vessel_id]["empty_g"] is None
    assert (await call(hass, "status"))["pending"][0]["kind"] == "vessel_weight"

    saved = await call(hass, "confirm_pending")
    assert saved["speech"] == "Saved. Your white plate, blue rim, weighs 520 grams empty."
    assert (await vessels(hass))[vessel_id]["empty_g"] == {"value": 520, "source": "explicit", "samples": 0}
    assert (await call(hass, "status"))["entries"] == [] and (await call(hass, "status"))["pending"] == []


@pytest.mark.usefixtures("photos")
async def test_a_named_vessel_is_spoken_by_name(hass: HomeAssistant, ai: FakeAI) -> None:
    vessel_id = (await empty_plate(hass, ai))["pending"]["vessel_id"]
    await call(hass, "confirm_pending", discard=True)
    await call(hass, "set_vessel", vessel_id=vessel_id, name="Blue plate")
    result = await photo(hass, ai, scene="empty_vessel_on_scale", reading=520, vessel_id=vessel_id)
    assert result["speech"].startswith("This is your Blue plate, empty, 520 grams")


@pytest.mark.usefixtures("photos")
async def test_nothing_is_stored_without_a_yes(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue(answer(scene="empty_vessel_on_scale", reading=520, food="Empty plate", kcal=0, new=PLATE))
    result = await call(hass, "log_photo", before=f"{ID}/before.jpg", confirm=True)
    assert result["pending"]["kind"] == "vessel_weight" and "entry" not in result
    assert (await vessels(hass))[result["pending"]["vessel_id"]]["empty_g"] is None
    await call(hass, "confirm_pending", discard=True)
    assert (await vessels(hass))[result["pending"]["vessel_id"]]["empty_g"] is None


@pytest.mark.usefixtures("photos")
async def test_a_corrected_weight_is_stored(hass: HomeAssistant, ai: FakeAI) -> None:
    vessel_id = (await empty_plate(hass, ai))["pending"]["vessel_id"]
    await call(hass, "confirm_pending", amount=530)
    assert (await vessels(hass))[vessel_id]["empty_g"]["value"] == 530
    await photo(hass, ai, scene="empty_vessel_on_scale", reading=520, vessel_id=vessel_id)
    await call(hass, "confirm_pending", amount=0.54, unit="kg")
    assert (await vessels(hass))[vessel_id]["empty_g"]["value"] == 540


@pytest.mark.usefixtures("photos")
async def test_a_low_confidence_dish_is_created_only_on_yes(hass: HomeAssistant, ai: FakeAI) -> None:
    result = await photo(hass, ai, scene="empty_vessel_on_scale", reading=410, food="Empty bowl", kcal=0, new=("bowl", "grey bowl"), confidence="low")
    assert result["pending"]["vessel_id"] is None and await vessels(hass) == {}
    await call(hass, "confirm_pending")
    (vessel,) = (await vessels(hass)).values()
    assert (vessel["type"], vessel["description"], vessel["empty_g"]["value"]) == ("bowl", "grey bowl", 410)


@pytest.mark.usefixtures("photos")
async def test_an_empty_dish_nobody_can_name_is_refused(hass: HomeAssistant, ai: FakeAI) -> None:
    with pytest.raises(ServiceValidationError):
        await photo(hass, ai, scene="empty_vessel_on_scale", reading=520, kcal=0)


@pytest.mark.usefixtures("photos")
async def test_food_on_a_known_plate_is_the_reading_minus_its_weight(hass: HomeAssistant, ai: FakeAI) -> None:
    vessel_id = await plate_with_weight(hass, ai, 520)
    result = await photo(hass, ai, scene="food_on_scale", reading=830, per100=150, dish=999, vessel_id=vessel_id)
    pending = result["pending"]
    assert (pending["kind"], pending["amount"], pending["unit"], pending["kcal"]) == ("food", 310, "g", 465)
    assert result["speech"] == "This looks like pasta, 310 grams, about 465 kilocalories. Shall I log it?"
    entry = (await call(hass, "confirm_pending"))["entry"]
    assert (entry["amount"], entry["unit"], entry["kcal"], entry["vessel_id"]) == (310, "g", 465, vessel_id)
    assert "kind" not in entry and "scale" not in entry


@pytest.mark.usefixtures("photos")
async def test_an_unknown_empty_weight_uses_the_ai_dish_estimate(hass: HomeAssistant, ai: FakeAI) -> None:
    result = await photo(hass, ai, scene="food_on_scale", reading=800, per100=100, dish=500, new=PLATE)
    pending = result["pending"]
    assert (pending["amount"], pending["unit"], pending["kcal"]) == (300, "g", 300)
    assert "about 300 grams of food, assuming the plate weighs about 500 grams" in result["speech"]
    assert (await vessels(hass))[pending["vessel_id"]]["empty_g"] is None  # an estimate is never stored


@pytest.mark.usefixtures("photos")
async def test_an_unreadable_scale_falls_back_to_the_normal_estimate(hass: HomeAssistant, ai: FakeAI) -> None:
    pending = (await photo(hass, ai, scene="food_on_scale", reading=None, per100=150, dish=500))["pending"]
    assert (pending["kind"], pending["unit"], pending["amount"], pending["kcal"]) == ("food", "plate", 1.0, 650)
    low = (await photo(hass, ai, scene="food_on_scale", reading=830, per100=150, dish=500, scale_confidence="low"))["pending"]
    assert (low["unit"], low["kcal"]) == ("plate", 650)


@pytest.mark.usefixtures("photos")
async def test_a_reading_below_the_dish_weight_falls_back(hass: HomeAssistant, ai: FakeAI) -> None:
    vessel_id = await plate_with_weight(hass, ai, 520)
    pending = (await photo(hass, ai, scene="food_on_scale", reading=400, per100=150, vessel_id=vessel_id))["pending"]
    assert (pending["unit"], pending["kcal"]) == ("plate", 650)
    no_rate = (await photo(hass, ai, scene="food_on_scale", reading=830, vessel_id=vessel_id))["pending"]
    assert (no_rate["unit"], no_rate["kcal"]) == ("plate", 650)


@pytest.mark.usefixtures("photos")
async def test_scale_grams_feed_the_content_weight(hass: HomeAssistant, ai: FakeAI) -> None:
    vessel_id = await plate_with_weight(hass, ai, 520)
    for reading in (820, 830, 840):
        await photo(hass, ai, scene="food_on_scale", reading=reading, per100=150, vessel_id=vessel_id)
        await call(hass, "confirm_pending")
    assert (await vessels(hass))[vessel_id]["content_g"] == {"value": 310, "source": "learned", "samples": 3}


@pytest.mark.usefixtures("photos")
async def test_the_context_mentions_a_pending_weight(hass: HomeAssistant, ai: FakeAI) -> None:
    await empty_plate(hass, ai)
    body = hass.states.get("sensor.food_intake_context").attributes["text"]
    assert "Open proposals: empty weight of white plate, blue rim, 520 g" in body


@pytest.mark.usefixtures("photos")
async def test_the_photo_asks_for_the_scene_and_the_reading(hass: HomeAssistant, ai: FakeAI) -> None:
    await photo(hass, ai)
    task = ai.tasks[-1]
    assert {"scene", "scale_reading_g", "scale_confidence", "kcal_per_100g", "empty_dish_g"} <= ai.fields(task)
    for word in ("empty_vessel_on_scale", "food_on_scale", "kg, oz or lb to grams"):
        assert word in task.instructions
