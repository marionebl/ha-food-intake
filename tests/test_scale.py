"""Tests for kitchen-scale photos: empty dishes and food on a scale."""

from __future__ import annotations

import logging
from pathlib import Path
import re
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
        "food": food, "fraction_eaten": 1.0, "kcal_eaten": kcal,
        "color": "yellow", "confidence": confidence, "water_ml": 0, "unit": "plate",
        "scale": scale_text(scene, reading, per100, dish, scale_confidence == "low"),
        "vessel": f"new|{new[0]}|{new[1]}" if new else vessel_id or "",
    }
    return data


def scale_text(scene: str, reading: float | None, per100: float | None, dish: float | None, unsure: bool) -> str:
    """The packed scale field: '', 'empty|reading' or 'food|reading|kcal per 100 g|empty dish or ?'."""
    if scene == "empty_vessel_on_scale":
        return f"empty|{reading:g}" if reading else "empty"
    if scene != "food_on_scale":
        return ""
    parts = ["food", f"{reading or 0:g}", f"{per100 or 0:g}", "?" if dish is None else f"{dish:g}"]
    return "|".join(parts + (["unsure"] if unsure else []))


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
    # Blank numbers from the AI are the same as no reading.
    ai.queue({**answer(), "scale": "food|||"})
    nulls = (await call(hass, "log_photo", before=f"{ID}/before.jpg"))["pending"]
    assert (nulls["unit"], nulls["kcal"]) == ("plate", 650)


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
    assert "scale" in ai.fields(task)
    for word in ("empty|", "food|", "kg, oz or lb to grams", "unsure"):
        assert word in task.instructions


@pytest.mark.usefixtures("photos")
async def test_a_hard_to_read_scale_is_still_used_and_the_speech_says_so(hass: HomeAssistant, ai: FakeAI) -> None:
    result = await photo(hass, ai, scene="food_on_scale", reading=830, per100=150, dish=500, scale_confidence="low")
    assert (result["pending"]["unit"], result["pending"]["amount"], result["pending"]["kcal"]) == ("g", 330, 495)
    assert "The scale was hard to read, please check." in result["speech"]
    sure = await photo(hass, ai, scene="food_on_scale", reading=830, per100=150, dish=500)
    assert "hard to read" not in sure["speech"]


@pytest.mark.usefixtures("photos")
async def test_food_straight_on_the_scale_has_no_tare(hass: HomeAssistant, ai: FakeAI) -> None:
    result = await photo(hass, ai, scene="food_on_scale", reading=180, per100=52, dish=0, food="Apple", kcal=95)
    pending = result["pending"]
    assert (pending["kind"], pending["amount"], pending["unit"], pending["kcal"]) == ("food", 180, "g", 94)
    assert pending["vessel_id"] is None and await vessels(hass) == {}
    assert result["speech"] == "This looks like Apple, 180 grams, about 94 kilocalories. Shall I log it?"
    assert "assuming" not in result["speech"]


@pytest.mark.usefixtures("photos")
async def test_an_unknown_tare_without_any_dish_estimate_falls_back(hass: HomeAssistant, ai: FakeAI) -> None:
    pending = (await photo(hass, ai, scene="food_on_scale", reading=180, per100=52, food="Apple", kcal=95))["pending"]
    assert (pending["unit"], pending["kcal"]) == ("plate", 95)


@pytest.mark.usefixtures("photos")
@pytest.mark.parametrize("text", ["nonsense", "food", "food|abc|150|500", "food|-5|150|500", "empty|abc", "|||", "food|830|150|500|0"])
async def test_a_malformed_scale_field_falls_back_to_the_normal_estimate(hass: HomeAssistant, ai: FakeAI, text: str) -> None:
    ai.queue({**answer(), "scale": text})
    pending = (await call(hass, "log_photo", before=f"{ID}/before.jpg"))["pending"]
    assert pending["kind"] == "food"
    assert (pending["unit"], pending["kcal"]) == (("g", 495) if text == "food|830|150|500|0" else ("plate", 650))


@pytest.mark.usefixtures("photos")
async def test_the_instruction_explains_the_scale_clearly(hass: HomeAssistant, ai: FakeAI) -> None:
    await photo(hass, ai)
    text = ai.tasks[-1].instructions
    for phrase in (
        "kitchen scale", "empty string when no kitchen scale is visible", "directly on the scale",
        "dish weight 0", "use ? when you cannot tell", "even when you are unsure",
    ):
        assert phrase in text, phrase


@pytest.mark.usefixtures("photos")
async def test_every_photo_path_makes_exactly_one_ai_call(hass: HomeAssistant, ai: FakeAI) -> None:
    vessel_id = await plate_with_weight(hass, ai, 520)
    await call(hass, "set_vessel", vessel_id=vessel_id, name="Blue plate")
    await call(hass, "set_container", container="glass", ml=300)
    for kw in (
        {}, {"scene": "empty_vessel_on_scale", "reading": 520, "vessel_id": vessel_id},
        {"scene": "food_on_scale", "reading": 830, "per100": 150, "vessel_id": vessel_id},
        {"scene": "food_on_scale", "reading": 180, "per100": 52, "dish": 0},
        {"scene": "food_on_scale", "reading": None, "per100": 52},
    ):
        before = len(ai.tasks)
        await photo(hass, ai, **kw)
        assert len(ai.tasks) == before + 1, kw
        await call(hass, "confirm_pending")
        assert len(ai.tasks) == before + 1, kw  # confirming without a change asks nothing
    before = len(ai.tasks)
    ai.queue(answer())
    await call(hass, "log_photo", before=f"{ID}/before.jpg", confirm=True)
    assert len(ai.tasks) == before + 1


@pytest.mark.usefixtures("photos")
async def test_the_ai_call_is_logged_with_time_size_and_result(hass: HomeAssistant, ai: FakeAI, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="custom_components.food_intake.ai")
    await photo(hass, ai, food="pasta")
    lines = [r.getMessage() for r in caplog.records if r.name == "custom_components.food_intake.ai"]
    timing = next(m for m in lines if " ms" in m)
    assert re.search(r"analyse meal photo.* took \d+ ms, prompt \d+ characters, 1 attachments, \d+ fields", timing)
    result = next(m for m in lines if "result" in m)
    assert "\n" not in result and '"food": "pasta"' in result and '"scale": ""' in result


@pytest.mark.usefixtures("photos")
async def test_the_photo_prompt_stays_small(hass: HomeAssistant, ai: FakeAI, setup: Any) -> None:
    await photo(hass, ai)
    assert len(ai.tasks[-1].instructions) < 2600
    store = setup.runtime_data.manager.store
    for n in range(14):
        store.vessels[f"v{n:02d}"] = {
            "id": f"v{n:02d}", "type": "cup", "description": "x" * 300, "first_seen": "2026-11-01T08:00:00+01:00",
            "last_seen": "2026-11-20T08:00:00+01:00", "seen_count": n + 1, "photos": [],
        }
    await photo(hass, ai)
    assert len(ai.tasks[-1].instructions) < 5200
