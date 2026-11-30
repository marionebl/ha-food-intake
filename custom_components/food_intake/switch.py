"""Switch for Food Intake: mark the current tracker day as a sick day."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import FoodIntakeConfigEntry, FoodIntakeCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FoodIntakeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switch."""
    async_add_entities([SickTodaySwitch(entry.runtime_data)])


class SickTodaySwitch(CoordinatorEntity[FoodIntakeCoordinator], SwitchEntity):
    """On while the current tracker day is a sick day."""

    _attr_has_entity_name = True
    _attr_translation_key = "sick_today"

    def __init__(self, coordinator: FoodIntakeCoordinator) -> None:
        super().__init__(coordinator)
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_sick_today"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry_id)}, name="Food Intake")

    @property
    def is_on(self) -> bool:
        # The snapshot is rebuilt at 04:00:05, so this follows the tracker day.
        return bool(self.coordinator.data["status"]["sick_day"])

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.manager.async_set_day_sick(None, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.manager.async_set_day_sick(None, False)
