"""Tests for setup, unload and options handling."""

from __future__ import annotations

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import call


async def test_setup_and_unload(setup: MockConfigEntry, hass: HomeAssistant) -> None:
    assert setup.state is ConfigEntryState.LOADED
    for name in ("log", "log_photo", "update_entry", "delete_entry", "status", "list_entries", "refresh_recipes"):
        assert hass.services.has_service("food_intake", name), name

    await hass.config_entries.async_unload(setup.entry_id)
    assert setup.state is ConfigEntryState.NOT_LOADED
    assert hass.states.get("sensor.food_intake_budget").state == "unavailable"
    with pytest.raises(ServiceValidationError):
        await call(hass, "status")


async def test_data_survives_a_reload(setup: MockConfigEntry, hass: HomeAssistant) -> None:
    await call(hass, "log", food="soup", kcal=300, color="green")
    await hass.config_entries.async_reload(setup.entry_id)
    assert (await call(hass, "status"))["eaten"] == 300


async def test_options_override_the_entry_data(setup: MockConfigEntry, hass: HomeAssistant) -> None:
    hass.config_entries.async_update_entry(setup, options={"start_budget": 1700, "goal_kg_per_week": -0.5})
    await hass.async_block_till_done()

    status = await call(hass, "status")
    assert status["base_budget"] == 1700
    assert status["budget"] == 1700
