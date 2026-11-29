"""Refreshes the sensors after changes, at the day boundary and every 30 minutes."""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_change
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import DAY_START_HOUR, DOMAIN, PLAN_HOUR
from .recipes import WEEK_ENTITY
from .manager import FoodIntakeManager

_LOGGER = logging.getLogger(__name__)

type FoodIntakeConfigEntry = ConfigEntry[FoodIntakeCoordinator]


class FoodIntakeCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Holds the manager and the latest snapshot for the sensors."""

    config_entry: FoodIntakeConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: FoodIntakeConfigEntry, manager: FoodIntakeManager
    ) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=timedelta(minutes=30)
        )
        self.manager = manager
        manager.on_change = self.async_refresh

    async def _async_update_data(self) -> dict[str, Any]:
        return await self.manager.async_snapshot()

    async def _async_close_day(self, now: datetime) -> None:
        """Store the row of the day that ended, then refresh for the new day."""
        await self.manager.async_close_day(now)
        await self.async_refresh()

    def async_track_entity(self, entity_id: str) -> None:
        """Refresh when the active energy entity changes, not only every 30 minutes."""

        @callback
        def _changed(event: Any) -> None:
            self.hass.async_create_task(self.async_refresh())

        self.config_entry.async_on_unload(
            async_track_state_change_event(self.hass, [entity_id], _changed)
        )

    def async_track_plan(self) -> None:
        """Estimate the plan's recipes at 05:00 and whenever the week changes."""

        @callback
        def _precompute(*_: Any) -> None:
            self.hass.async_create_task(self.manager.async_precompute_plan())

        @callback
        def _week(event: Any) -> None:
            old, new = event.data.get("old_state"), event.data.get("new_state")
            if old is not None and new is not None and old.state != new.state:
                _precompute()

        self.config_entry.async_on_unload(
            async_track_time_change(self.hass, _precompute, hour=PLAN_HOUR, minute=0, second=0)
        )
        self.config_entry.async_on_unload(async_track_state_change_event(self.hass, [WEEK_ENTITY], _week))

    def async_track_day_boundary(self) -> None:
        """Refresh just after 04:00 so the daily sensors reset."""

        @callback
        def _boundary(now: datetime) -> None:
            self.hass.async_create_task(self._async_close_day(now))

        self.config_entry.async_on_unload(
            async_track_time_change(
                self.hass, _boundary, hour=DAY_START_HOUR, minute=0, second=5
            )
        )
