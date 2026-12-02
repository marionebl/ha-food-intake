"""Named glasses: define by name, log by name, correct entries."""

from __future__ import annotations

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.food_intake import vessels

from .conftest import call

pytestmark = pytest.mark.usefixtures("setup")


async def glass(hass: HomeAssistant, name: str = "big glass", ml: int = 400, **extra: object) -> dict:
    return (await call(hass, "add_vessel", name=name, type="glass", volume_ml=ml, **extra))["vessel"]


async def test_a_named_glass_is_added_with_its_size(hass: HomeAssistant) -> None:
    vessel = await glass(hass)
    assert (vessel["name"], vessel["type"]) == ("big glass", "glass")
    assert vessel["volume_ml"] == {"value": 400, "source": "explicit", "samples": 0}
    listed = (await call(hass, "list_vessels"))["vessels"]
    assert [v["id"] for v in listed] == [vessel["id"]]


async def test_a_second_glass_with_the_same_name_is_refused(hass: HomeAssistant) -> None:
    await glass(hass)
    with pytest.raises(ServiceValidationError, match="already"):
        await glass(hass, name="Big Glass", ml=500)


async def test_water_in_a_named_glass_uses_its_size(hass: HomeAssistant) -> None:
    await glass(hass)
    entry = (await call(hass, "log", food="water", amount=2, unit="glass", vessel="BIG glass"))["entry"]
    assert entry["water_ml"] == 800 and entry["unit"] == "glass"


async def test_the_unit_follows_the_vessel_type_when_not_given(hass: HomeAssistant) -> None:
    await glass(hass)
    entry = (await call(hass, "log", food="water", vessel="big glass"))["entry"]
    assert (entry["unit"], entry["water_ml"]) == ("glass", 400)


async def test_an_unknown_glass_name_is_refused(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError, match="Unknown vessel"):
        await call(hass, "log", food="water", vessel="tiny glass")


async def test_set_vessel_finds_a_glass_by_name(hass: HomeAssistant) -> None:
    await glass(hass)
    resp = await call(hass, "set_vessel", vessel_id="big glass", volume_ml=450)
    assert resp["vessel"]["volume_ml"]["value"] == 450


async def test_changing_the_amount_rescales_the_water_of_a_container_drink(hass: HomeAssistant) -> None:
    await glass(hass)
    entry = (await call(hass, "log", food="water", amount=1, vessel="big glass"))["entry"]
    status = await call(hass, "update_entry", entry_id=entry["id"], amount=2)
    assert status["entries"][0]["water_ml"] == 800 and status["water_ml"] == 800


async def test_an_explicit_water_value_wins_over_the_rescale(hass: HomeAssistant) -> None:
    await glass(hass)
    entry = (await call(hass, "log", food="water", amount=1, vessel="big glass"))["entry"]
    status = await call(hass, "update_entry", entry_id=entry["id"], amount=2, water_ml=700)
    assert status["entries"][0]["water_ml"] == 700


async def test_moving_an_entry_to_another_glass_changes_its_water(hass: HomeAssistant) -> None:
    await glass(hass)
    small = await glass(hass, name="small glass", ml=200)
    entry = (await call(hass, "log", food="water", amount=1, vessel="big glass"))["entry"]
    status = await call(hass, "update_entry", entry_id=entry["id"], vessel="small glass")
    updated = status["entries"][0]
    assert (updated["water_ml"], updated["vessel_id"]) == (200, small["id"])


async def test_an_entry_without_a_known_size_keeps_its_water_when_the_amount_changes(hass: HomeAssistant) -> None:
    entry = (await call(hass, "log", food="soup", kcal=100, color="green", water_ml=300, unit="bowl"))["entry"]
    status = await call(hass, "update_entry", entry_id=entry["id"], amount=2)
    assert status["entries"][0]["water_ml"] == 300


def test_every_named_vessel_reaches_the_agent_text() -> None:
    items = [
        {"name": f"glass {n}", "description": "d", "seen_count": 1, "volume_ml": {"value": 100 + n}, "content_g": None, "empty_g": None}
        for n in range(5)
    ]
    text = vessels.summary(items)
    assert all(f"glass {n} {100 + n} ml" in text for n in range(5))


def test_named_vessels_come_first_in_the_photo_prompt() -> None:
    registry = {
        "a": {"id": "a", "type": "glass", "description": "seen often", "seen_count": 9, "last_seen": "2026-11-01"},
        "b": {"id": "b", "type": "glass", "name": "big glass", "description": "new", "seen_count": 1, "last_seen": "2026-11-01"},
    }
    lines = vessels.prompt_text(registry).splitlines()[1:]
    assert lines[0].startswith("- b:")
