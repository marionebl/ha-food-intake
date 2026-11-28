"""Weight history from the recorder."""

from __future__ import annotations

from datetime import datetime, timedelta
from functools import partial
import math

from homeassistant.components.recorder import get_instance, history
from homeassistant.core import HomeAssistant

# 28 day window plus warm-up for the trend.
HISTORY_DAYS = 35


async def async_weight_readings(
    hass: HomeAssistant, entity_id: str, now: datetime
) -> list[tuple[datetime, float]]:
    """Numeric states of the weight entity over the last 35 days, oldest first."""
    states = await get_instance(hass).async_add_executor_job(
        partial(
            history.get_significant_states,
            hass,
            now - timedelta(days=HISTORY_DAYS),
            now,
            [entity_id],
            include_start_time_state=True,
            significant_changes_only=False,
            no_attributes=True,
        )
    )
    readings = []
    for state in states.get(entity_id, []):
        try:
            value = float(state.state)
        except ValueError:
            continue
        if math.isfinite(value):
            readings.append((state.last_updated, value))
    return readings
