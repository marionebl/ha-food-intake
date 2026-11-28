"""Tests for kalorien.log_photo."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .conftest import FakeAI, call

pytestmark = pytest.mark.usefixtures("setup")

ID = "media-source://media_source/local/kalorien"
ANSWER = {
    "food": "lentil curry",
    "kcal_total_plate": 800,
    "fraction_eaten": 0.75,
    "kcal_eaten": 600,
    "color": "green",
    "confidence": "medium",
    "recipe_match_hint": "Lentil Curry",
}


@pytest.fixture
def photos(media_dir: Path) -> Path:
    folder = media_dir / "kalorien"
    folder.mkdir()
    for name in ("before.jpg", "after.jpg"):
        (folder / name).write_bytes(b"\xff\xd8jpeg")
    return folder


async def test_before_and_after_are_sent_as_attachments(hass: HomeAssistant, ai: FakeAI, photos: Path) -> None:
    ai.queue(dict(ANSWER))
    await call(hass, "log_photo", before=f"{ID}/before.jpg", after=f"{ID}/after.jpg")

    task = ai.tasks[0]
    assert [(a.media_content_id, a.mime_type) for a in task.attachments] == [
        (f"{ID}/before.jpg", "image/jpeg"),
        (f"{ID}/after.jpg", "image/jpeg"),
    ]
    assert ai.fields(task) == {
        "food", "kcal_total_plate", "fraction_eaten", "kcal_eaten", "color", "confidence", "recipe_match_hint",
    }
    assert "before photo" in task.instructions and "after photo" in task.instructions


async def test_entry_stores_the_eaten_part(hass: HomeAssistant, ai: FakeAI, photos: Path) -> None:
    ai.queue(dict(ANSWER))
    resp = await call(hass, "log_photo", before=f"{ID}/before.jpg", after=f"{ID}/after.jpg", note="lunch")

    entry = resp["entry"]
    assert entry["food"] == "lentil curry"
    assert entry["kcal"] == 600
    assert (entry["amount"], entry["unit"]) == (0.75, "plate")
    assert (entry["color"], entry["confidence"], entry["source"], entry["note"]) == ("green", "medium", "photo", "lunch")
    assert entry["recipe_id"] == "r1"
    assert entry["photos"] == [f"{ID}/before.jpg", f"{ID}/after.jpg"]
    assert resp["speech"].startswith("Logged: lentil curry, 600 kcal.")
    assert resp["today"]["eaten"] == 600


async def test_without_after_photo_everything_counts_as_eaten(hass: HomeAssistant, ai: FakeAI, photos: Path) -> None:
    ai.queue(dict(ANSWER))
    resp = await call(hass, "log_photo", before=f"{ID}/before.jpg", source="shortcut")

    task = ai.tasks[0]
    assert len(task.attachments) == 1
    assert "no after photo" in task.instructions.lower()
    assert "all eaten" in task.instructions.lower()
    assert resp["entry"]["source"] == "shortcut"
    assert resp["entry"]["photos"] == [f"{ID}/before.jpg"]


async def test_absolute_paths_under_the_media_dir_are_accepted(
    hass: HomeAssistant, ai: FakeAI, photos: Path
) -> None:
    ai.queue(dict(ANSWER))
    await call(hass, "log_photo", before=str(photos / "before.jpg"))
    assert ai.tasks[0].attachments[0].media_content_id == f"{ID}/before.jpg"


@pytest.mark.parametrize("path", ["/etc/passwd", "relative/photo.jpg", "{media}/../secret.jpg"])
async def test_paths_outside_the_media_dir_are_rejected(
    hass: HomeAssistant, ai: FakeAI, media_dir: Path, path: str
) -> None:
    with pytest.raises(ServiceValidationError):
        await call(hass, "log_photo", before=path.format(media=media_dir))
    assert ai.tasks == []


async def test_prompt_lists_recipe_titles(hass: HomeAssistant, ai: FakeAI, photos: Path) -> None:
    ai.queue(dict(ANSWER))
    await call(hass, "log_photo", before=f"{ID}/before.jpg")
    instructions = ai.tasks[0].instructions
    assert "Lentil Curry" in instructions and "Pumpkin Soup" in instructions


async def test_unmatched_hint_leaves_recipe_empty(hass: HomeAssistant, ai: FakeAI, photos: Path) -> None:
    ai.queue({**ANSWER, "recipe_match_hint": ""})
    resp = await call(hass, "log_photo", before=f"{ID}/before.jpg")
    assert resp["entry"]["recipe_id"] is None


async def test_ai_answer_is_checked(hass: HomeAssistant, ai: FakeAI, photos: Path) -> None:
    ai.queue({**ANSWER, "color": "purple"})
    with pytest.raises(HomeAssistantError, match="color"):
        await call(hass, "log_photo", before=f"{ID}/before.jpg")
    assert (await call(hass, "status"))["entries"] == []
