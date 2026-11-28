"""Tests for update_entry, delete_entry, list_entries, refresh_recipes."""

from __future__ import annotations

import probatio
import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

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


async def test_refresh_recipes_forces_a_reload(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    await hass.services.async_call("food_intake", "refresh_recipes", blocking=True)
    await hass.services.async_call("food_intake", "refresh_recipes", blocking=True)
    assert aioclient_mock.call_count == 2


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
