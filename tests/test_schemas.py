"""A guard against the API limit on the complexity of structured output schemas."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import probatio
import pytest

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse

from .conftest import FakeAI, call, local

pytestmark = pytest.mark.usefixtures("setup")

ID = "media-source://media_source/local/food_intake"
MAX_FIELDS, MAX_OPTIONAL = 12, 8
PHOTO_MAX_OPTIONAL = 4  # the photo schema is the biggest one, so it gets the tightest optional limit


def counts(task: Any) -> tuple[int, int]:
    keys = list(task.structure.schema)
    return len(keys), sum(isinstance(key, probatio.Optional) for key in keys)


async def test_every_schema_the_integration_sends_stays_small(hass: HomeAssistant, ai: FakeAI, media_dir: Path, setup: Any) -> None:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "p.jpg").write_bytes(b"\xff\xd8jpeg")
    client = setup.runtime_data.manager._ai

    async def get_items(call_: ServiceCall) -> dict[str, Any]:
        return {"todo.vorrat": {"items": [{"summary": "Edamame", "description": "500 g", "status": "needs_action"}]}}

    hass.services.async_register("todo", "get_items", get_items, supports_response=SupportsResponse.ONLY)
    await call(hass, "log", food="lunch", kcal=100, color="yellow", when=local(2026, 11, 28, 12, 0).isoformat())

    ai.queue({"color": "green"})
    await client.async_color("apple")
    ai.queue({"kcal": 1, "color": "green", "confidence": "high"})
    await call(hass, "log", food="muesli")  # the text estimate
    ai.queue({"kcal_per_serving": 1, "color": "green"})
    await client.async_estimate_recipe({"title": "x", "ingredients": []})
    ai.queue({"grams": 10})
    await client.async_portion_grams("x")
    ai.queue({"kcal": 1, "confidence": "high"})
    await client.async_estimate_portion("x", 1, "plate", 500, [])
    ai.queue({"food": "x", "fraction_eaten": 1, "kcal_eaten": 1, "color": "green", "confidence": "high"})
    await call(hass, "log_photo", before=f"{ID}/p.jpg")
    ai.queue({"items": "250 g edamame", "total_kcal": 100, "total_protein_g": 10})
    await call(hass, "suggest_snack")
    ai.queue({"idea1": "x|stock|y|100|10|green|"})
    await call(hass, "suggest_meal", meal="dinner")
    ai.queue({"name": "x", "kcal": 1, "nutrients": "", "basis": "g", "serving": "", "visual": ""})
    await client.async_read_label(f"{ID}/p.jpg", None)

    by_name = {task.name: counts(task) for task in ai.tasks}
    assert len(by_name) == 9, by_name
    for name, (fields, optional) in by_name.items():
        assert fields <= MAX_FIELDS and optional <= MAX_OPTIONAL, (name, fields, optional)
        if name.endswith("analyse meal photo"):
            assert optional <= PHOTO_MAX_OPTIONAL, (name, fields, optional)
    snack = by_name["Food Intake: suggest snack"]
    assert snack == (3, 0)
    assert by_name["Food Intake: suggest meal"] == (3, 2)


async def test_the_photo_instruction_names_every_required_field_once(hass: HomeAssistant, ai: FakeAI, media_dir: Path) -> None:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "p.jpg").write_bytes(b"\xff\xd8jpeg")
    ai.queue({"food": "x", "fraction_eaten": 1, "kcal_eaten": 1, "color": "green", "confidence": "high"})
    await call(hass, "log_photo", before=f"{ID}/p.jpg")
    task = ai.tasks[-1]
    required = [str(k) for k in task.structure.schema if not isinstance(k, probatio.Optional)]
    assert len(required) >= 8
    for name in required:
        assert task.instructions.count(f"`{name}`") == 1, name
