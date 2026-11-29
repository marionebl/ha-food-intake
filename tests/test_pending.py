"""Tests for the photo proposal and confirm_pending."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import aiohttp
import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from .conftest import FakeAI, call

pytestmark = pytest.mark.usefixtures("setup")

ID = "media-source://media_source/local/food_intake"
ANSWER = {
    "food": "pizza", "kcal_total_plate": 900, "fraction_eaten": 1.0, "kcal_eaten": 900,
    "color": "orange", "confidence": "high", "recipe_match_hint": "",
}
URL = "/api/food_intake/photo"


@pytest.fixture
def photos(setup: object, media_dir: Path) -> Path:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "before.jpg").write_bytes(b"\xff\xd8jpeg")
    return folder


async def propose(hass: HomeAssistant, ai: FakeAI, **answer: Any) -> dict[str, Any]:
    ai.queue({**ANSWER, **answer})
    return await call(hass, "log_photo", before=f"{ID}/before.jpg", note="dinner")


async def status(hass: HomeAssistant) -> dict[str, Any]:
    return await call(hass, "status")


@pytest.mark.usefixtures("photos")
async def test_a_photo_proposes_and_stores_nothing(hass: HomeAssistant, ai: FakeAI) -> None:
    resp = await propose(hass, ai)

    assert set(resp) == {"pending", "speech"}
    pending = resp["pending"]
    assert (pending["food"], pending["amount"], pending["unit"], pending["kcal"]) == ("pizza", 1.0, "plate", 900)
    assert (pending["color"], pending["water_ml"], pending["note"], pending["confidence"]) == ("orange", 0, "dinner", "high")
    assert pending["photos"] == [f"{ID}/before.jpg"]
    assert pending["ts"].startswith("2026-11-28T12:00:00+01:00") and pending["id"]
    assert resp["speech"] == "This looks like pizza, 1 plate, about 900 kilocalories. Shall I log it?"
    assert (await call(hass, "list_entries"))["entries"] == []
    today = await status(hass)
    assert today["eaten"] == 0
    assert [p["id"] for p in today["pending"]] == [pending["id"]]


@pytest.mark.usefixtures("photos")
async def test_the_question_mentions_drink_and_the_eaten_part(hass: HomeAssistant, ai: FakeAI) -> None:
    resp = await propose(hass, ai, food="latte", fraction_eaten=0.5, kcal_eaten=120, color="yellow", water_ml=200)
    assert resp["speech"] == (
        "This looks like latte, 0.5 plate, about 120 kilocalories and 200 millilitres of water. Shall I log it?"
    )


@pytest.mark.usefixtures("photos")
async def test_confirm_true_logs_at_once(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue(dict(ANSWER))
    resp = await call(hass, "log_photo", before=f"{ID}/before.jpg", confirm=True)
    assert resp["entry"]["kcal"] == 900 and "pending" not in resp
    assert (await status(hass))["pending"] == []


@pytest.mark.usefixtures("photos")
async def test_confirm_logs_the_proposal_with_the_time_of_the_photo(hass: HomeAssistant, ai: FakeAI, freezer) -> None:
    pending = (await propose(hass, ai))["pending"]
    freezer.move_to("2026-11-28 12:30:00+01:00")

    resp = await call(hass, "confirm_pending")

    entry = resp["entry"]
    assert (entry["food"], entry["kcal"], entry["color"], entry["unit"], entry["source"]) == ("pizza", 900, "orange", "plate", "photo")
    assert entry["ts"] == pending["ts"] and entry["photos"] == pending["photos"] and entry["note"] == "dinner"
    assert {"entry", "today", "speech", "nudge"} <= set(resp)
    assert resp["speech"].startswith("Logged: pizza, 900 kilocalories.")
    assert resp["today"]["eaten"] == 900 and resp["today"]["pending"] == []
    assert len((await call(hass, "list_entries"))["entries"]) == 1


@pytest.mark.usefixtures("photos")
async def test_the_nudge_comes_with_the_confirmation_only(hass: HomeAssistant, ai: FakeAI) -> None:
    resp = await propose(hass, ai)
    assert "nudge" not in resp and "drink" not in resp["speech"]
    confirmed = await call(hass, "confirm_pending")
    assert confirmed["nudge"].startswith("Nothing to drink logged today yet.")


@pytest.mark.usefixtures("photos")
async def test_discard_removes_the_proposal(hass: HomeAssistant, ai: FakeAI) -> None:
    await propose(hass, ai)
    assert await call(hass, "confirm_pending", discard=True) == {"speech": "Okay, not logged."}
    assert (await status(hass))["pending"] == []
    assert (await call(hass, "list_entries"))["entries"] == []


async def test_nothing_to_confirm(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError, match="Nothing to confirm"):
        await call(hass, "confirm_pending")
    with pytest.raises(ServiceValidationError, match="Nothing to confirm"):
        await call(hass, "confirm_pending", discard=True)
    with pytest.raises(ServiceValidationError, match="Nothing to confirm"):
        await call(hass, "confirm_pending", pending_id="nope")


@pytest.mark.usefixtures("photos")
async def test_default_is_the_newest_and_an_id_picks_another(hass: HomeAssistant, ai: FakeAI, freezer) -> None:
    first = (await propose(hass, ai, food="first"))["pending"]
    freezer.move_to("2026-11-28 12:05:00+01:00")
    second = (await propose(hass, ai, food="second"))["pending"]
    assert [p["food"] for p in (await status(hass))["pending"]] == ["second", "first"]

    assert (await call(hass, "confirm_pending", pending_id=first["id"]))["entry"]["food"] == "first"
    assert [p["id"] for p in (await status(hass))["pending"]] == [second["id"]]
    assert (await call(hass, "confirm_pending"))["entry"]["food"] == "second"


@pytest.mark.usefixtures("photos")
async def test_amount_correction_scales_kcal_and_water(hass: HomeAssistant, ai: FakeAI) -> None:
    await propose(hass, ai, food="smoothie", kcal_eaten=600, kcal_total_plate=600, color="yellow", water_ml=200)
    entry = (await call(hass, "confirm_pending", amount=0.5))["entry"]
    assert (entry["amount"], entry["kcal"], entry["water_ml"], entry["food"]) == (0.5, 300, 100, "smoothie")
    assert len(ai.tasks) == 1


@pytest.mark.usefixtures("photos")
async def test_explicit_values_win_over_scaling(hass: HomeAssistant, ai: FakeAI) -> None:
    await propose(hass, ai, kcal_eaten=600, kcal_total_plate=600, color="yellow", water_ml=200)
    entry = (await call(hass, "confirm_pending", amount=2, kcal=999, color="green"))["entry"]
    assert (entry["amount"], entry["kcal"], entry["water_ml"], entry["color"]) == (2.0, 999, 400, "green")
    await propose(hass, ai, water_ml=200)
    entry = (await call(hass, "confirm_pending", amount=2, water_ml=50))["entry"]
    assert (entry["kcal"], entry["water_ml"]) == (1800, 50)


@pytest.mark.usefixtures("photos")
async def test_a_unit_correction_alone_is_estimated_again(hass: HomeAssistant, ai: FakeAI) -> None:
    await propose(hass, ai)
    ai.queue({"kcal": 300, "color": "orange", "confidence": "low", "water_ml": 0})
    entry = (await call(hass, "confirm_pending", unit="slice"))["entry"]
    assert (entry["unit"], entry["amount"], entry["kcal"]) == ("slice", 1.0, 300)


@pytest.mark.usefixtures("photos")
async def test_food_correction_without_kcal_asks_the_text_estimate(hass: HomeAssistant, ai: FakeAI) -> None:
    await propose(hass, ai)
    ai.queue({"kcal": 350, "color": "yellow", "confidence": "medium", "water_ml": 0})

    entry = (await call(hass, "confirm_pending", food="calzone"))["entry"]

    assert (entry["food"], entry["kcal"], entry["color"], entry["confidence"], entry["recipe_id"]) == ("calzone", 350, "yellow", "medium", None)
    task = ai.tasks[-1]
    assert "calzone" in task.instructions and ai.fields(task) >= {"kcal", "color", "water_ml"}
    assert not task.attachments


@pytest.mark.usefixtures("photos")
async def test_food_correction_with_kcal_needs_no_estimate(hass: HomeAssistant, ai: FakeAI) -> None:
    await propose(hass, ai)
    entry = (await call(hass, "confirm_pending", food="calzone", kcal=500))["entry"]
    assert (entry["food"], entry["kcal"], entry["color"]) == ("calzone", 500, "orange")
    assert len(ai.tasks) == 1


@pytest.mark.usefixtures("photos")
async def test_the_proposal_survives_a_restart(hass: HomeAssistant, ai: FakeAI, setup, hass_storage: dict) -> None:
    pending = (await propose(hass, ai))["pending"]
    await hass.config_entries.async_reload(setup.entry_id)
    await hass.async_block_till_done()
    assert [p["id"] for p in (await status(hass))["pending"]] == [pending["id"]]
    assert (await call(hass, "confirm_pending"))["entry"]["food"] == "pizza"


@pytest.mark.usefixtures("photos")
async def test_proposals_older_than_two_hours_are_dropped(hass: HomeAssistant, ai: FakeAI, freezer) -> None:
    await propose(hass, ai)
    freezer.move_to("2026-11-28 13:59:00+01:00")
    assert len((await status(hass))["pending"]) == 1
    freezer.move_to("2026-11-28 14:01:00+01:00")
    assert (await status(hass))["pending"] == []
    with pytest.raises(ServiceValidationError, match="Nothing to confirm"):
        await call(hass, "confirm_pending")


@pytest.mark.usefixtures("photos")
async def test_only_the_five_newest_are_kept(hass: HomeAssistant, ai: FakeAI, freezer) -> None:
    for n in range(6):
        freezer.move_to(f"2026-11-28 12:0{n}:00+01:00")
        await propose(hass, ai, food=f"meal {n}")
    assert [p["food"] for p in (await status(hass))["pending"]] == [f"meal {n}" for n in (5, 4, 3, 2, 1)]


async def test_the_endpoint_proposes_by_default(hass: HomeAssistant, hass_client, ai: FakeAI) -> None:
    ai.queue(dict(ANSWER))
    data = aiohttp.FormData()
    data.add_field("photo", b"\xff\xd8x", filename="photo.jpg", content_type="image/jpeg")
    resp = await (await hass_client()).post(URL, data=data)

    assert resp.status == 200
    body = await resp.json()
    assert set(body) == {"pending", "speech"}
    assert body["pending"]["food"] == "pizza" and body["pending"]["photos"]
    assert body["speech"].endswith("Shall I log it?")
    assert (await call(hass, "list_entries"))["entries"] == []


@pytest.mark.parametrize(("value", "logs"), [("true", True), ("1", True), ("false", False), ("", False)])
async def test_the_endpoint_confirm_field(hass: HomeAssistant, hass_client, ai: FakeAI, value: str, logs: bool) -> None:
    ai.queue(dict(ANSWER))
    data = aiohttp.FormData()
    data.add_field("confirm", value)
    data.add_field("photo", b"\xff\xd8x", filename="photo.jpg", content_type="image/jpeg")
    body = await (await (await hass_client()).post(URL, data=data)).json()
    assert ("entry" in body) is logs


# --- unit changes and the water guard ----------------------------------------------------------


@pytest.mark.usefixtures("photos")
async def test_a_drink_corrected_to_350_ml_gets_350_water_and_no_kcal(hass: HomeAssistant, ai: FakeAI) -> None:
    # The live case: the photo proposal says 1 plate (unit "plate") with 250 ml of water.
    await propose(hass, ai, food="Glass of plain water", kcal_eaten=0, kcal_total_plate=0, color="green", water_ml=250)
    entry = (await call(hass, "confirm_pending", amount=350, unit="ml"))["entry"]
    assert (entry["amount"], entry["unit"], entry["water_ml"], entry["kcal"]) == (350.0, "ml", 350, 0)
    assert len(ai.tasks) == 1


@pytest.mark.usefixtures("photos")
async def test_litres_and_the_kcal_of_a_sweet_drink_scale_with_the_volume(hass: HomeAssistant, ai: FakeAI) -> None:
    await propose(hass, ai, food="juice", kcal_eaten=100, kcal_total_plate=100, color="yellow", water_ml=200)
    entry = (await call(hass, "confirm_pending", amount=0.5, unit="L"))["entry"]
    assert (entry["water_ml"], entry["kcal"]) == (500, 250)


@pytest.mark.usefixtures("photos")
async def test_ml_for_something_without_water_is_estimated_again(hass: HomeAssistant, ai: FakeAI) -> None:
    await propose(hass, ai)  # pizza, no water
    ai.queue({"kcal": 50, "color": "yellow", "confidence": "low", "water_ml": 0})
    entry = (await call(hass, "confirm_pending", amount=100, unit="ml"))["entry"]
    assert (entry["kcal"], entry["water_ml"], entry["unit"]) == (50, 0, "ml")
    assert "100 ml" in ai.tasks[-1].instructions


@pytest.mark.usefixtures("photos")
async def test_the_same_unit_still_scales_in_any_case(hass: HomeAssistant, ai: FakeAI) -> None:
    await propose(hass, ai, kcal_eaten=600, kcal_total_plate=600, color="yellow", water_ml=200)
    entry = (await call(hass, "confirm_pending", amount=2, unit="Plate"))["entry"]
    assert (entry["amount"], entry["kcal"], entry["water_ml"], entry["unit"]) == (2.0, 1200, 400, "Plate")
    assert len(ai.tasks) == 1


@pytest.mark.usefixtures("photos")
async def test_a_new_unit_is_estimated_again_with_the_ai(hass: HomeAssistant, ai: FakeAI) -> None:
    await propose(hass, ai)
    ai.queue({"kcal": 320, "color": "yellow", "confidence": "medium", "water_ml": 0})
    entry = (await call(hass, "confirm_pending", amount=200, unit="g"))["entry"]
    assert (entry["amount"], entry["unit"], entry["kcal"], entry["water_ml"]) == (200.0, "g", 320, 0)
    assert "200 g pizza" in ai.tasks[-1].instructions and not ai.tasks[-1].attachments


@pytest.mark.usefixtures("photos")
async def test_explicit_values_win_after_a_unit_change(hass: HomeAssistant, ai: FakeAI) -> None:
    await propose(hass, ai, food="water", kcal_eaten=0, kcal_total_plate=0, color="green", water_ml=250)
    entry = (await call(hass, "confirm_pending", amount=350, unit="ml", water_ml=300, kcal=3))["entry"]
    assert (entry["water_ml"], entry["kcal"]) == (300, 3)
    await propose(hass, ai)
    entry = (await call(hass, "confirm_pending", amount=200, unit="g", kcal=400, water_ml=0))["entry"]
    assert (entry["kcal"], entry["water_ml"]) == (400, 0)
    assert len(ai.tasks) == 2  # no estimate when both are given


@pytest.mark.usefixtures("photos")
async def test_a_failed_correction_keeps_the_proposal(hass: HomeAssistant, ai: FakeAI) -> None:
    await propose(hass, ai)
    ai.queue({"kcal": 100, "color": "green", "confidence": "low", "water_ml": 6000})
    with pytest.raises(ServiceValidationError, match="more than 5 litres"):
        await call(hass, "confirm_pending", amount=200, unit="g")
    assert len((await status(hass))["pending"]) == 1
    assert (await call(hass, "list_entries"))["entries"] == []


async def test_more_than_5_litres_in_one_entry_is_refused(hass: HomeAssistant, ai: FakeAI) -> None:
    with pytest.raises(ServiceValidationError, match="That is more than 5 litres in one entry"):
        await call(hass, "log", food="water", amount=5001, unit="ml")
    with pytest.raises(ServiceValidationError, match="more than 5 litres"):
        await call(hass, "log", food="tea", kcal=1, color="green", water_ml=5001)
    ai.queue({"kcal": 0, "color": "green", "confidence": "low", "water_ml": 9000})
    with pytest.raises(ServiceValidationError, match="more than 5 litres"):
        await call(hass, "log", food="a swimming pool")
    assert (await call(hass, "list_entries"))["entries"] == []
    entry = (await call(hass, "log", food="water", amount=5, unit="l"))["entry"]
    assert entry["water_ml"] == 5000


async def test_the_guard_covers_update_entry_and_photos(hass: HomeAssistant, ai: FakeAI, media_dir: Path) -> None:
    entry = (await call(hass, "log", food="tea", kcal=1, color="green", water_ml=200))["entry"]
    with pytest.raises(ServiceValidationError, match="more than 5 litres"):
        await call(hass, "update_entry", entry_id=entry["id"], water_ml=87500)
    assert (await call(hass, "list_entries"))["entries"][0]["water_ml"] == 200

    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "before.jpg").write_bytes(b"\xff\xd8jpeg")
    ai.queue({**ANSWER, "water_ml": 6000})
    with pytest.raises(ServiceValidationError, match="more than 5 litres"):
        await call(hass, "log_photo", before=f"{ID}/before.jpg")
    assert (await status(hass))["pending"] == []
