"""Weight history from the recorder."""

from __future__ import annotations

from datetime import datetime, timedelta
from functools import partial
import math

from homeassistant.components.recorder import get_instance, history
from homeassistant.core import HomeAssistant, State

# 28 day window plus warm-up for the trend.
HISTORY_DAYS = 35


async def async_state_history(
    hass: HomeAssistant, entity_id: str, now: datetime, include_start_state: bool = True
) -> list[State]:
    """States of an entity over the last 35 days, optionally with the one at the window start."""
    states = await get_instance(hass).async_add_executor_job(
        partial(
            history.get_significant_states,
            hass,
            now - timedelta(days=HISTORY_DAYS),
            now,
            [entity_id],
            include_start_time_state=include_start_state,
            significant_changes_only=False,
            no_attributes=True,
        )
    )
    return states.get(entity_id, [])


async def async_weight_readings(
    hass: HomeAssistant, entity_id: str, now: datetime
) -> list[tuple[datetime, float]]:
    """Numeric states of the weight entity over the last 35 days, oldest first."""
    readings = []
    for state in await async_state_history(hass, entity_id, now):
        try:
            value = float(state.state)
        except ValueError:
            continue
        if math.isfinite(value):
            readings.append((state.last_updated, value))
    return readings
