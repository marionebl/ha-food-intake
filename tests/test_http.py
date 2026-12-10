"""Tests for POST /api/food_intake/photo."""

from __future__ import annotations

from pathlib import Path
import re

import aiohttp
import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .conftest import FakeAI

pytestmark = pytest.mark.usefixtures("setup")

URL = "/api/food_intake/photo"
ANSWER = {
    "food": "pizza", "fraction_eaten": 1.0, "kcal_eaten": 900,
    "color": "orange", "confidence": "high", "recipe_match_hint": "",
}


def form(**files: tuple[bytes, str] | str) -> aiohttp.FormData:
    data = aiohttp.FormData()
    if "confirm" not in files:
        data.add_field("confirm", "true")
    for name, value in files.items():
        if isinstance(value, tuple):
            data.add_field(name, value[0], filename=f"{name}.jpg", content_type=value[1])
        else:
            data.add_field(name, value)
    return data


async def test_upload_saves_the_photo_and_logs_the_entry(hass_client, ai: FakeAI, media_dir: Path) -> None:
    ai.queue(dict(ANSWER))
    client = await hass_client()

    resp = await client.post(URL, data=form(photo=(b"\xff\xd8photo", "image/jpeg"), note="dinner"))

    assert resp.status == 200
    body = await resp.json()
    assert body["entry"]["food"] == "pizza"
    assert body["entry"]["kcal"] == 900
    assert body["entry"]["source"] == "shortcut"
    assert body["entry"]["note"] == "dinner"
    assert body["today"]["eaten"] == 900
    assert body["speech"].startswith("Logged: pizza, 900 kilocalories.")

    saved = [p.relative_to(media_dir).as_posix() for p in (media_dir / "food_intake").rglob("*.jpg")]
    assert len(saved) == 1
    assert re.fullmatch(r"food_intake/2026-11-28/[0-9a-f-]{36}\.jpg", saved[0])
    assert (media_dir / saved[0]).read_bytes() == b"\xff\xd8photo"
    assert body["entry"]["photos"] == [f"media-source://media_source/local/{saved[0]}"]
    assert [a.media_content_id for a in ai.tasks[0].attachments] == body["entry"]["photos"]


async def test_note_is_optional(hass_client, ai: FakeAI) -> None:
    ai.queue(dict(ANSWER))
    client = await hass_client()
    resp = await client.post(URL, data=form(photo=(b"\xff\xd8x", "image/jpeg")))
    assert resp.status == 200
    assert len(ai.tasks[0].attachments) == 1
    assert (await resp.json())["entry"]["note"] is None


async def test_the_dashboard_can_name_its_source(hass_client, ai: FakeAI) -> None:
    ai.queue(dict(ANSWER))
    client = await hass_client()
    resp = await client.post(URL, data=form(photo=(b"\xff\xd8x", "image/jpeg"), source="dashboard"))
    assert resp.status == 200
    assert (await resp.json())["entry"]["source"] == "dashboard"


@pytest.mark.parametrize("source", ["voice", "claude", "photo", "manual", "shortcut"])
async def test_every_known_source_is_accepted(hass_client, ai: FakeAI, source: str) -> None:
    ai.queue(dict(ANSWER))
    client = await hass_client()
    resp = await client.post(URL, data=form(photo=(b"\xff\xd8x", "image/jpeg"), source=source))
    assert resp.status == 200 and (await resp.json())["entry"]["source"] == source


@pytest.mark.parametrize("source", ["bogus", "", "Dashboard "])
async def test_an_unknown_source_is_a_400_and_nothing_is_asked_or_saved(hass_client, ai: FakeAI, media_dir: Path, source: str) -> None:
    client = await hass_client()
    resp = await client.post(URL, data=form(photo=(b"\xff\xd8x", "image/jpeg"), source=source))
    assert resp.status == 400 and "source" in (await resp.json())["message"]
    assert ai.tasks == [] and not list(media_dir.rglob("*.jpg"))


async def test_before_instead_of_photo_is_rejected_naming_photo(hass_client, ai: FakeAI, media_dir: Path) -> None:
    client = await hass_client()
    resp = await client.post(URL, data=form(before=(b"\xff\xd8x", "image/jpeg")))
    assert resp.status == 400
    assert "photo" in (await resp.json())["message"]
    assert ai.tasks == []
    assert not list(media_dir.rglob("*.jpg"))


async def test_before_and_after_are_ignored_next_to_a_photo(hass_client, ai: FakeAI, media_dir: Path) -> None:
    ai.queue(dict(ANSWER))
    client = await hass_client()
    resp = await client.post(
        URL, data=form(photo=(b"\xff\xd8p", "image/jpeg"), before=(b"\xff\xd8b", "image/jpeg"), after=(b"\xff\xd8a", "image/jpeg"))
    )
    assert resp.status == 200
    assert len(list((media_dir / "food_intake").rglob("*.jpg"))) == 1
    assert len(ai.tasks[0].attachments) == 1


async def test_png_is_accepted(hass_client, ai: FakeAI, media_dir: Path) -> None:
    ai.queue(dict(ANSWER))
    client = await hass_client()
    resp = await client.post(URL, data=form(photo=(b"\x89PNG", "image/png")))
    assert resp.status == 200
    assert list((media_dir / "food_intake").rglob("*.png"))
    assert ai.tasks[0].attachments[0].mime_type == "image/png"


async def test_other_content_types_are_rejected(hass_client, ai: FakeAI, media_dir: Path) -> None:
    client = await hass_client()
    resp = await client.post(URL, data=form(photo=(b"hello", "text/plain")))
    assert resp.status == 400
    assert ai.tasks == []
    assert not (media_dir / "food_intake").exists()


async def test_missing_photo_is_rejected(hass_client, ai: FakeAI) -> None:
    client = await hass_client()
    resp = await client.post(URL, data=form(note="only a note"))
    assert resp.status == 400
    assert ai.tasks == []


async def test_files_over_15_mb_are_rejected(hass_client, ai: FakeAI, media_dir: Path) -> None:
    client = await hass_client()
    big = b"\xff" * (15 * 1024 * 1024 + 1)
    resp = await client.post(URL, data=form(photo=(big, "image/jpeg")))
    assert resp.status == 413
    assert ai.tasks == []
    assert not list(media_dir.rglob("*.jpg"))


async def test_exactly_15_mb_is_accepted(hass_client, ai: FakeAI) -> None:
    ai.queue(dict(ANSWER))
    client = await hass_client()
    resp = await client.post(URL, data=form(photo=(b"\xff" * (15 * 1024 * 1024), "image/jpeg")))
    assert resp.status == 200


async def test_authentication_is_required(hass_client_no_auth) -> None:
    client = await hass_client_no_auth()
    resp = await client.post(URL, data=form(photo=(b"\xff\xd8x", "image/jpeg")))
    assert resp.status == 401


async def test_ai_failure_returns_an_error(hass_client, ai: FakeAI) -> None:
    ai.queue(HomeAssistantError("boom"))
    client = await hass_client()
    resp = await client.post(URL, data=form(photo=(b"\xff\xd8x", "image/jpeg")))
    assert resp.status == 500
    assert "error" in await resp.json()


async def test_not_loaded_returns_503(hass: HomeAssistant, hass_client, setup) -> None:
    await hass.config_entries.async_unload(setup.entry_id)
    client = await hass_client()
    resp = await client.post(URL, data=form(photo=(b"\xff\xd8x", "image/jpeg")))
    assert resp.status == 503


async def test_a_failed_ai_call_is_tried_again(hass_client, ai: FakeAI, monkeypatch) -> None:
    monkeypatch.setattr("custom_components.food_intake.ai._RETRY_PAUSE", 0)
    ai.queue(HomeAssistantError("overloaded"), dict(ANSWER))
    client = await hass_client()

    resp = await client.post(URL, data=form(photo=(b"\xff\xd8photo", "image/jpeg")))

    assert resp.status == 200
    assert (await resp.json())["entry"]["food"] == "pizza"
    assert len(ai.tasks) == 2


async def test_three_failed_ai_calls_give_an_error(hass_client, ai: FakeAI, monkeypatch) -> None:
    monkeypatch.setattr("custom_components.food_intake.ai._RETRY_PAUSE", 0)
    ai.queue(*[HomeAssistantError("overloaded")] * 3)
    client = await hass_client()

    resp = await client.post(URL, data=form(photo=(b"\xff\xd8photo", "image/jpeg")))

    assert resp.status == 500
    assert len(ai.tasks) == 3
