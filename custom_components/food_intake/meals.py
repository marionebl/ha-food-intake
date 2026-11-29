"""Meals: entries close together on one tracker day. Pure functions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any

from homeassistant.util import dt as dt_util

from .const import LOW_KCAL_DRINK

MEAL_GAP = timedelta(minutes=45)


def is_drink(entry: Mapping[str, Any]) -> bool:
    """Water-only drinks are not part of any meal."""
    return entry["water_ml"] > 0 and entry["kcal"] <= LOW_KCAL_DRINK


def assign(entries: Sequence[Mapping[str, Any]]) -> dict[str, str | None]:
    """meal_id per entry id for the entries of one tracker day.

    An entry less than 45 minutes after the previous non-drink entry joins its meal.
    The meal id is the id of the meal's first entry.
    """
    result: dict[str, str | None] = {}
    previous = meal = None
    stamped = []
    for entry in entries:
        parsed = dt_util.parse_datetime(entry["ts"])
        assert parsed is not None
        stamped.append((parsed, entry))
    for ts, entry in sorted(stamped, key=lambda item: item[0]):
        if is_drink(entry):
            result[entry["id"]] = None
            continue
        if previous is None or ts - previous >= MEAL_GAP:
            meal = entry["id"]
        result[entry["id"]] = meal
        previous = ts
    return result
