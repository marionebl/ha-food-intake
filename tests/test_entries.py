"""Tests for update_entry, delete_entry, list_entries."""

from __future__ import annotations

import probatio
import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from .conftest import call

pytestmark = pytest.mark.usefixtures("setup")


async def _log(hass: HomeAssistant, food: str = "soup", kcal: int = 300, **extra) -> dict:
    return (await call(hass, "log", food=food, kcal=kcal, color="green", **extra))["entry"]


async def test_update_entry_changes_given_fields_only(hass: HomeAssistant) -> None:
    entry = await _log(hass)
    status = await call(
        hass, "update_entry", entry_id=entry["id"], kcal=450, food="big soup", amount=2, unit="bowl",
        color="yellow", note="n", when="2026-11-28T09:00:00",
    )
    assert status["eaten"] == 450
    updated = status["entries"][0]
    assert (updated["kcal"], updated["food"], updated["amount"], updated["unit"], updated["color"], updated["note"]) == (
        450, "big soup", 2.0, "bowl", "yellow", "n",
    )
    assert updated["ts"].startswith("2026-11-28T09:00:00+01:00")
    assert updated["id"] == entry["id"] and updated["source"] == "manual"
    assert "when" not in updated
    assert status["colors"] == {"green": 0, "yellow": 450, "orange": 0}


async def test_update_with_only_kcal_keeps_everything_else(hass: HomeAssistant) -> None:
    entry = await _log(hass)
    status = await call(hass, "update_entry", entry_id=entry["id"], kcal=100)
    assert status["entries"][0] == {**entry, "kcal": 100}


async def test_moving_an_entry_to_another_day_moves_it_between_statuses(hass: HomeAssistant) -> None:
    entry = await _log(hass)
    await call(hass, "update_entry", entry_id=entry["id"], when="2026-11-26T12:00:00")
    assert (await call(hass, "status"))["eaten"] == 0
    assert (await call(hass, "status", date="2026-11-26"))["eaten"] == 300


async def test_update_unknown_entry_fails(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError):
        await call(hass, "update_entry", entry_id="nope", kcal=1)


async def test_delete_entry_returns_updated_status(hass: HomeAssistant) -> None:
    keep = await _log(hass, "keep", 100)
    gone = await _log(hass, "gone", 200)
    status = await call(hass, "delete_entry", entry_id=gone["id"])
    assert status["eaten"] == 100
    assert [e["id"] for e in status["entries"]] == [keep["id"]]


async def test_delete_unknown_entry_fails(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError):
        await call(hass, "delete_entry", entry_id="nope")


async def test_list_entries_by_day_range_inclusive(hass: HomeAssistant) -> None:
    await _log(hass, "a", 100, when="2026-11-25T12:00:00")
    await _log(hass, "b", 100, when="2026-11-26T22:00:00")
    await _log(hass, "late", 100, when="2026-11-27T02:00:00")  # still the 26th
    await _log(hass, "c", 100, when="2026-11-28T08:00:00")

    resp = await call(hass, "list_entries", start="2026-11-26", end="2026-11-26")
    assert [e["food"] for e in resp["entries"]] == ["b", "late"]

    resp = await call(hass, "list_entries", start="2026-11-25", end="2026-11-28")
    assert [e["food"] for e in resp["entries"]] == ["a", "b", "late", "c"]


async def test_list_entries_defaults_to_today(hass: HomeAssistant) -> None:
    await _log(hass, "old", 100, when="2026-11-20T12:00:00")
    await _log(hass, "now", 100)
    resp = await call(hass, "list_entries")
    assert [e["food"] for e in resp["entries"]] == ["now"]


async def test_status_and_list_only_support_responses(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("food_intake", "status", {}, blocking=True)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("food_intake", "list_entries", {}, blocking=True)


async def test_log_works_with_and_without_response(hass: HomeAssistant) -> None:
    await hass.services.async_call("food_intake", "log", {"food": "x", "kcal": 1, "color": "green"}, blocking=True)
    resp = await call(hass, "log", food="y", kcal=1, color="green")
    assert resp["entry"]["food"] == "y"


async def test_bad_date_is_rejected(hass: HomeAssistant) -> None:
    with pytest.raises(probatio.Invalid):
        await call(hass, "status", date="yesterday-ish")


# --- the recipe of an entry ---------------------------------------------------------------------------------


async def _synced(hass: HomeAssistant, setup, food: str = "A bowl of spaghetti bolognese", kcal: int = 550) -> dict:
    """An entry the Health outbox already sent."""
    entry = await _log(hass, food, kcal)
    setup.runtime_data.manager.store.get_entry(entry["id"])["health_synced"] = True
    return entry


RECIPE = "7c3f32b6-65f1-4f4d-acdc-830d87485459"


async def test_setting_the_recipe_changes_nothing_else_on_a_synced_entry(hass: HomeAssistant, setup, ai) -> None:
    entry = await _synced(hass, setup)
    status = await call(hass, "update_entry", entry_id=entry["id"], recipe_id=RECIPE)
    updated = status["entries"][0]
    assert updated["recipe_id"] == RECIPE
    assert updated["recipe_url"] == f"https://preperoni-gamma.vercel.app/recipes/{RECIPE}"
    assert (updated["kcal"], updated["food"], updated["color"], updated["health_synced"]) == (550, entry["food"], "green", True)
    assert updated.get("protein_g") == entry.get("protein_g") and ai.tasks == []
    stored = setup.runtime_data.manager.store.get_entry(entry["id"])
    assert stored["kcal"] == 550 and stored["health_synced"] is True and "recipe_url" not in stored
    assert status["eaten"] == 550


async def test_an_empty_recipe_id_clears_it(hass: HomeAssistant, setup) -> None:
    entry = await _log(hass, "soup", 300)
    await call(hass, "update_entry", entry_id=entry["id"], recipe_id="x1")
    updated = (await call(hass, "update_entry", entry_id=entry["id"], recipe_id=""))["entries"][0]
    assert updated["recipe_id"] is None and updated["recipe_url"] is None


async def test_an_unknown_recipe_id_is_accepted_without_a_lookup(hass: HomeAssistant, setup, ai) -> None:
    entry = await _log(hass, "soup", 300)
    updated = (await call(hass, "update_entry", entry_id=entry["id"], recipe_id="no-such-recipe"))["entries"][0]
    assert updated["recipe_id"] == "no-such-recipe" and ai.tasks == []


async def test_other_edits_leave_the_recipe_alone_and_a_food_change_with_a_recipe_keeps_the_new_one(hass: HomeAssistant, setup) -> None:
    entry = await _log(hass, "soup", 300)
    await call(hass, "update_entry", entry_id=entry["id"], recipe_id="r1")
    kept = (await call(hass, "update_entry", entry_id=entry["id"], kcal=310, food="big soup", color="yellow"))["entries"][0]
    assert kept["recipe_id"] == "r1"  # update_entry never cleared it
    both = (await call(hass, "update_entry", entry_id=entry["id"], food="stew", recipe_id="r2"))["entries"][0]
    assert both["recipe_id"] == "r2"
