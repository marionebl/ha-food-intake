"""Active energy from Apple Health: a daily cumulative kcal sensor."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime
import math

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .weights import async_state_history


def daily_active(states: Iterable[tuple[datetime, str]]) -> dict[date, float]:
    """Maximum numeric state per local calendar date of `last_changed`.

    The sensor keeps yesterday's final value after midnight until the phone syncs;
    its last_changed is still yesterday, so it does not count for today. After a
    restart Home Assistant republishes that value with a new last_changed of
    today: a first value of a day that equals the last value before it is skipped.
    """
    numeric: list[tuple[datetime, float]] = []
    for last_changed, state in states:
        try:
            value = float(state)
        except ValueError:
            continue
        if math.isfinite(value):
            numeric.append((last_changed, value))

    active: dict[date, float] = {}
    previous: float | None = None  # last value of an earlier day
    current_day: date | None = None
    last_value: float | None = None
    for last_changed, value in sorted(numeric, key=lambda item: item[0]):
        day = dt_util.as_local(last_changed).date()
        if day != current_day:
            previous = last_value
            current_day = day
        last_value = value
        if day not in active and value == previous:
            continue
        active[day] = max(active.get(day, value), value)
    return active


async def async_active_energy(
    hass: HomeAssistant, entity_id: str, now: datetime
) -> dict[date, float]:
    """Active energy per calendar day from recorder history plus the current state."""
    states = [(s.last_changed, s.state) for s in await async_state_history(hass, entity_id, now, include_start_state=False)]
    if current := hass.states.get(entity_id):
        states.append((current.last_changed, current.state))
    return daily_active(states)
