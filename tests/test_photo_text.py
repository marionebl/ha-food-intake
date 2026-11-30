"""Tests for POST /api/food_intake/photo_text."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

import aiohttp
import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .conftest import FakeAI, call
from .test_schemas import MAX_FIELDS, MAX_OPTIONAL, counts

pytestmark = pytest.mark.usefixtures("setup")

URL = "/api/food_intake/photo_text"
JPEG = (b"\xff\xd8photo", "image/jpeg")


def form(**fields: tuple[bytes, str] | str) -> aiohttp.FormData:
    data = aiohttp.FormData()
    for name, value in fields.items():
        if isinstance(value, tuple):
            data.add_field(name, value[0], filename=f"{name}.jpg", content_type=value[1])
        else:
            data.add_field(name, value)
    return data


async def post(hass_client: Any, **fields: tuple[bytes, str] | str) -> Any:
    client = await hass_client()
    return await client.post(URL, data=form(**fields))


@pytest.mark.parametrize(
    ("topic", "text"),
    [("shopping", "Milch, Eier"), ("inventory", "Eier: 6 Stück, Milch: 1,5 l"), ("weight", "85.4")],
)
async def test_each_topic_returns_the_text(hass_client, ai: FakeAI, topic: str, text: str) -> None:
    ai.queue({"text": text, "confidence": "high"})

    resp = await post(hass_client, photo=JPEG, topic=topic)

    assert resp.status == 200
    assert await resp.json() == {"topic": topic, "text": text, "confidence": "high"}
    assert len(ai.tasks) == 1


async def test_one_ai_call_with_the_photo_attached_and_a_small_schema(hass_client, ai: FakeAI, media_dir: Path) -> None:
    ai.queue({"text": "Milch", "confidence": "medium"})
    await post(hass_client, photo=JPEG, topic="shopping")

    task = ai.tasks[0]
    saved = [p.relative_to(media_dir).as_posix() for p in (media_dir / "food_intake").rglob("*.jpg")]
    assert len(saved) == 1 and re.fullmatch(r"food_intake/2026-11-28/[0-9a-f-]{36}\.jpg", saved[0])
    assert [a.media_content_id for a in task.attachments] == [f"media-source://media_source/local/{saved[0]}"]
    assert ai.fields(task) == {"text", "confidence"}
    assert counts(task)[0] <= MAX_FIELDS and counts(task)[1] <= MAX_OPTIONAL
    options = {str(k): v for k, v in task.structure.schema.items()}
    assert [o["value"] if isinstance(o, dict) else o for o in options["confidence"].config["options"]] == [
        "low", "medium", "high"
    ]


async def test_the_shopping_prompt(hass_client, ai: FakeAI) -> None:
    ai.queue({"text": "Milch", "confidence": "low"})
    await post(hass_client, photo=JPEG, topic="shopping")

    text = ai.tasks[0].instructions.lower()
    assert "shopping list" in text and "german" in text and "comma" in text and "quantit" in text


async def test_the_inventory_prompt(hass_client, ai: FakeAI) -> None:
    ai.queue({"text": "Eier: 6 Stück", "confidence": "low"})
    await post(hass_client, photo=JPEG, topic="inventory")

    text = ai.tasks[0].instructions
    assert "name: quantity" in text
    for unit in ("g", "kg", "ml", "l", "Stück"):
        assert unit in text
    assert "decimal comma" in text and "Eier: 6 Stück, Milch: 1,5 l" in text


async def test_the_weight_prompt(hass_client, ai: FakeAI) -> None:
    ai.queue({"text": "not readable", "confidence": "low"})
    await post(hass_client, photo=JPEG, topic="weight")

    text = ai.tasks[0].instructions.lower()
    assert "scale" in text and "kilograms" in text and "not readable" in text


async def test_the_note_goes_into_the_prompt(hass_client, ai: FakeAI) -> None:
    ai.queue({"text": "Milch", "confidence": "low"})
    await post(hass_client, photo=JPEG, topic="shopping", note="only the fridge door")
    assert "only the fridge door" in ai.tasks[0].instructions


async def test_nothing_is_logged_or_stored_but_the_photo(hass: HomeAssistant, hass_client, ai: FakeAI, hass_storage: dict, setup: Any) -> None:
    store = setup.runtime_data.manager.store
    before = (list(store.entries), list(store.weights), list(store.pending()))
    ai.queue({"text": "85.4", "confidence": "high"})

    await post(hass_client, photo=JPEG, topic="weight")

    assert (list(store.entries), list(store.weights), list(store.pending())) == before
    assert (await call(hass, "health_pending"))["items"] == []


@pytest.mark.parametrize("topic", ["", "food", "Shopping", "weights"])
async def test_a_missing_or_unknown_topic_is_a_400(hass_client, ai: FakeAI, media_dir: Path, topic: str) -> None:
    resp = await post(hass_client, photo=JPEG, topic=topic)
    assert resp.status == 400 and "topic" in (await resp.json())["message"]
    assert ai.tasks == [] and not list(media_dir.rglob("*.jpg"))


async def test_no_topic_field_is_a_400(hass_client, ai: FakeAI, media_dir: Path) -> None:
    resp = await post(hass_client, photo=JPEG)
    assert resp.status == 400 and "topic" in (await resp.json())["message"]
    assert ai.tasks == [] and not list(media_dir.rglob("*.jpg"))


async def test_a_missing_photo_is_a_400(hass_client, ai: FakeAI) -> None:
    resp = await post(hass_client, topic="shopping", before=JPEG)  # multipart, but no field `photo`
    assert resp.status == 400 and "photo" in (await resp.json())["message"]
    assert ai.tasks == []


async def test_other_content_types_are_rejected(hass_client, ai: FakeAI, media_dir: Path) -> None:
    resp = await post(hass_client, photo=(b"hello", "text/plain"), topic="shopping")
    assert resp.status == 400
    assert ai.tasks == [] and not (media_dir / "food_intake").exists()


async def test_png_is_accepted(hass_client, ai: FakeAI, media_dir: Path) -> None:
    ai.queue({"text": "Milch", "confidence": "low"})
    resp = await post(hass_client, photo=(b"\x89PNG", "image/png"), topic="shopping")
    assert resp.status == 200 and list((media_dir / "food_intake").rglob("*.png"))


async def test_files_over_15_mb_are_rejected(hass_client, ai: FakeAI, media_dir: Path) -> None:
    resp = await post(hass_client, photo=(b"\xff" * (15 * 1024 * 1024 + 1), "image/jpeg"), topic="shopping")
    assert resp.status == 413
    assert ai.tasks == [] and not list(media_dir.rglob("*.jpg"))


async def test_authentication_is_required(hass_client_no_auth) -> None:
    client = await hass_client_no_auth()
    resp = await client.post(URL, data=form(photo=JPEG, topic="shopping"))
    assert resp.status == 401


async def test_ai_failure_returns_an_error(hass_client, ai: FakeAI) -> None:
    ai.queue(HomeAssistantError("boom"))
    resp = await post(hass_client, photo=JPEG, topic="shopping")
    assert resp.status == 500 and "error" in await resp.json()


async def test_an_answer_without_text_is_an_error(hass_client, ai: FakeAI) -> None:
    ai.queue({"confidence": "high"})
    resp = await post(hass_client, photo=JPEG, topic="shopping")
    assert resp.status == 500


async def test_an_unknown_confidence_becomes_low(hass_client, ai: FakeAI) -> None:
    ai.queue({"text": "Milch", "confidence": "certain"})
    resp = await post(hass_client, photo=JPEG, topic="shopping")
    assert (await resp.json())["confidence"] == "low"


async def test_not_loaded_returns_503(hass: HomeAssistant, hass_client, setup: Any) -> None:
    await hass.config_entries.async_unload(setup.entry_id)
    resp = await post(hass_client, photo=JPEG, topic="shopping")
    assert resp.status == 503
