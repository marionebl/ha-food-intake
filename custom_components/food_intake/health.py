"""Values that must reach Apple Health: items built from entries and weights."""

from __future__ import annotations

from typing import Any

from homeassistant.util import dt as dt_util

WEIGHT_PREFIX = "weight:"


def entry_items(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Energy and water items of a food entry; none when both are 0."""
    when = dt_util.as_local(dt_util.parse_datetime(entry["ts"])).isoformat()  # type: ignore[arg-type]
    items = []
    if entry["kcal"] > 0:
        items.append(
            {"id": f"{entry['id']}:energy", "kind": "dietary_energy", "value": entry["kcal"], "unit": "kcal", "when": when}
        )
    if entry["water_ml"] > 0:
        items.append(
            {"id": f"{entry['id']}:water", "kind": "water", "value": entry["water_ml"], "unit": "mL", "when": when}
        )
    return items


def is_locked(entry: dict[str, Any]) -> bool:
    """True when a Health item of the entry was sent or is being sent; the Shortcut cannot change or delete it."""
    return bool(entry.get("health_synced") or entry.get("health_marked")) and bool(entry_items(entry))


def weight_item(weight: dict[str, Any]) -> dict[str, Any]:
    """The Health item of a weight record."""
    when = dt_util.as_local(dt_util.parse_datetime(weight["ts"])).isoformat()  # type: ignore[arg-type]
    return {"id": f"{WEIGHT_PREFIX}{weight['id']}", "kind": "weight", "value": weight["kg"], "unit": "kg", "when": when}
