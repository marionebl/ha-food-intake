"""Tests for food_intake.log_photo."""

from __future__ import annotations

from pathlib import Path

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.food_intake import feedback

from .conftest import FakeAI, FakePreperoni, call

pytestmark = pytest.mark.usefixtures("setup")

ID = "media-source://media_source/local/food_intake"
ANSWER = {
    "food": "lentil curry",
    "fraction_eaten": 0.75,
    "kcal_eaten": 600,
    "color": "green",
    "confidence": "medium",
    "recipe_match_hint": "Lentil Curry",
}


@pytest.fixture
def photos(media_dir: Path) -> Path:
    folder = media_dir / "food_intake"
    folder.mkdir()
    for name in ("before.jpg", "after.jpg"):
        (folder / name).write_bytes(b"\xff\xd8jpeg")
    return folder


async def test_before_and_after_are_sent_as_attachments(hass: HomeAssistant, ai: FakeAI, photos: Path) -> None:
    ai.queue(dict(ANSWER))
    await call(hass, "log_photo", confirm=True, before=f"{ID}/before.jpg", after=f"{ID}/after.jpg")

    task = ai.tasks[0]
    assert [(a.media_content_id, a.mime_type) for a in task.attachments] == [
        (f"{ID}/before.jpg", "image/jpeg"),
        (f"{ID}/after.jpg", "image/jpeg"),
    ]
    assert ai.fields(task) == {
        "food", "fraction_eaten", "kcal_eaten", "color", "confidence", "recipe_match_hint", "lighter_swap",
        "water_ml", "unit", "food_key", "vessel", "scale",
    }
    assert "before photo" in task.instructions and "after photo" in task.instructions


async def test_entry_stores_the_eaten_part(
    hass: HomeAssistant, ai: FakeAI, photos: Path, preperoni: FakePreperoni
) -> None:
    ai.queue(dict(ANSWER))
    resp = await call(hass, "log_photo", confirm=True, before=f"{ID}/before.jpg", after=f"{ID}/after.jpg", note="lunch")

    entry = resp["entry"]
    assert entry["food"] == "lentil curry"
    assert entry["kcal"] == 600
    assert (entry["amount"], entry["unit"]) == (0.75, "plate")
    assert (entry["color"], entry["confidence"], entry["source"], entry["note"]) == ("green", "medium", "photo", "lunch")
    assert entry["recipe_id"] == "r1"
    assert entry["photos"] == [f"{ID}/before.jpg", f"{ID}/after.jpg"]
    assert resp["speech"].startswith("Logged: lentil curry, 600 kilocalories.")
    assert resp["today"]["eaten"] == 600


async def test_single_photo_prompt_covers_plate_and_leftovers(hass: HomeAssistant, ai: FakeAI, photos: Path) -> None:
    ai.queue(dict(ANSWER))
    resp = await call(hass, "log_photo", confirm=True, before=f"{ID}/before.jpg", source="shortcut")

    task = ai.tasks[0]
    assert len(task.attachments) == 1
    text = task.instructions.lower()
    assert "what he is eating or ate" in text or "eating or ate" in text
    assert "leftovers" in text and "emptied plate" in text
    assert "after photo" not in text
    assert resp["entry"]["source"] == "shortcut"
    assert resp["entry"]["photos"] == [f"{ID}/before.jpg"]


async def test_absolute_paths_under_the_media_dir_are_accepted(
    hass: HomeAssistant, ai: FakeAI, photos: Path
) -> None:
    ai.queue(dict(ANSWER))
    await call(hass, "log_photo", confirm=True, before=str(photos / "before.jpg"))
    assert ai.tasks[0].attachments[0].media_content_id == f"{ID}/before.jpg"


@pytest.mark.parametrize("path", ["/etc/passwd", "relative/photo.jpg", "{media}/../secret.jpg"])
async def test_paths_outside_the_media_dir_are_rejected(
    hass: HomeAssistant, ai: FakeAI, media_dir: Path, path: str
) -> None:
    with pytest.raises(ServiceValidationError):
        await call(hass, "log_photo", confirm=True, before=path.format(media=media_dir))
    assert ai.tasks == []


async def test_unmatched_hint_leaves_recipe_empty(hass: HomeAssistant, ai: FakeAI, photos: Path) -> None:
    ai.queue({**ANSWER, "recipe_match_hint": ""})
    resp = await call(hass, "log_photo", confirm=True, before=f"{ID}/before.jpg")
    assert resp["entry"]["recipe_id"] is None


async def test_ai_answer_is_checked(hass: HomeAssistant, ai: FakeAI, photos: Path) -> None:
    ai.queue({**ANSWER, "color": "purple"})
    with pytest.raises(HomeAssistantError, match="color"):
        await call(hass, "log_photo", confirm=True, before=f"{ID}/before.jpg")
    assert (await call(hass, "status"))["entries"] == []


async def test_photo_with_an_orange_meal_gets_the_ai_swap(hass: HomeAssistant, ai: FakeAI, photos: Path) -> None:
    ai.queue({**ANSWER, "food": "pizza", "kcal_eaten": 900, "color": "orange", "recipe_match_hint": "",
              "lighter_swap": "a thin-crust veggie pizza"})
    resp = await call(hass, "log_photo", confirm=True, before=f"{ID}/before.jpg")

    assert "lighter_swap" in ai.fields(ai.tasks[0])
    assert resp["speech"].removesuffix(" " + resp["nudge"]).endswith(" A lighter swap next time: a thin-crust veggie pizza.")


async def test_photo_with_a_green_meal_gets_the_encouraging_line(hass: HomeAssistant, ai: FakeAI, photos: Path) -> None:
    ai.queue({**ANSWER, "recipe_match_hint": ""})
    resp = await call(hass, "log_photo", confirm=True, before=f"{ID}/before.jpg")
    assert any(feedback.TEMPLATES[key] in resp["speech"] for key in feedback.GREEN_KEYS)


async def test_the_dashboard_is_a_source_of_log_photo(hass: HomeAssistant, ai: FakeAI, photos: Path) -> None:
    ai.queue(dict(ANSWER))
    resp = await call(hass, "log_photo", confirm=True, before=f"{ID}/before.jpg", source="dashboard")
    assert resp["entry"]["source"] == "dashboard"  # type: ignore[index]
