"""One button per standard meal: a tap logs the whole meal."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant, callback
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
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def _add_new() -> None:
        new = [key for key in coordinator.manager.store.standard_meals if key not in known]
        known.update(new)
        async_add_entities(StandardMealButton(coordinator, key) for key in new)

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


class StandardMealButton(CoordinatorEntity[FoodIntakeCoordinator], ButtonEntity):
    _attr_has_entity_name = True
    _attr_icon = "mdi:silverware-fork-knife"

    def __init__(self, coordinator: FoodIntakeCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._key = key
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_meal_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry_id)}, name="Food Intake")

    @property
    def _meal(self) -> dict | None:
        return self.coordinator.manager.store.standard_meals.get(self._key)

    @property
    def name(self) -> str:
        return f"Log {self._meal['name'] if self._meal else self._key}"

    @property
    def available(self) -> bool:
        return self._meal is not None

    @property
    def extra_state_attributes(self) -> dict:
        meal = self._meal
        return {"meal": self._key, "items": [i["food"] for i in meal["items"]]} if meal else {}

    async def async_press(self) -> None:
        await self.coordinator.manager.async_log_meal(self._key, None, 1, "dashboard")
