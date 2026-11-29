"""What Mario's glasses, cups, bowls and plates hold, learned and set. Pure functions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from statistics import median
from typing import Any

from homeassistant.util import dt as dt_util

DRINK_CONTAINERS = ("glass", "cup", "mug", "bottle", "bowl")
FOOD_CONTAINERS = ("plate", "bowl")
CONTAINERS = ("glass", "cup", "mug", "bottle", "bowl", "plate")
CONTAINER_UNITS = ("glass", "cup", "mug", "bottle", "bowl", "plate", "piece", "slice", "portion", "g", "ml")
LEARN_NEWEST = 20
MIN_FROM_CORRECTIONS = 1
MIN_FROM_ENTRIES = 3
MIN_FACTOR_CORRECTIONS = 2
FACTOR_RANGE = (0.3, 2.0)
_WORDS = ("glass", "cup", "mug", "bottle", "bowl", "plate", "piece", "slice")
_ML = {"ml": 1, "l": 1000}


def canonical_unit(unit: str) -> str:
    """The singular lowercase unit: "Glasses" is "glass"."""
    text = unit.strip().lower()
    for suffix in ("es", "s"):
        if text.endswith(suffix) and text[: -len(suffix)] in _WORDS:
            return text[: -len(suffix)]
    return text


def stamp_of(ts: str) -> float:
    parsed = dt_util.parse_datetime(ts)
    return parsed.timestamp() if parsed else 0.0


def newest(samples: list[tuple[float, float]]) -> list[float]:
    return [value for _, value in sorted(samples, reverse=True)[:LEARN_NEWEST]]


def learned_ml(
    entries: Sequence[Mapping[str, Any]], corrections: Sequence[Mapping[str, Any]]
) -> dict[str, int]:
    """Volume per drink container: corrections to ml or l win over logged entries."""
    fixed: dict[str, list[tuple[float, float]]] = {c: [] for c in DRINK_CONTAINERS}
    logged: dict[str, list[tuple[float, float]]] = {c: [] for c in DRINK_CONTAINERS}
    for record in corrections:
        old, new = record["proposed"], record["confirmed"]
        container = canonical_unit(old["unit"])
        factor = _ML.get(canonical_unit(new["unit"]))
        if container in fixed and factor and old["amount"] > 0:
            fixed[container].append((stamp_of(record["ts"]), new["amount"] * factor / old["amount"]))
    for entry in entries:
        container = canonical_unit(entry["unit"])
        if container in logged and entry["water_ml"] > 0 and entry["amount"] > 0:
            logged[container].append((stamp_of(entry["ts"]), entry["water_ml"] / entry["amount"]))
    result: dict[str, int] = {}
    for container in DRINK_CONTAINERS:
        if len(fixed[container]) >= MIN_FROM_CORRECTIONS:
            result[container] = round(median(newest(fixed[container])))
        elif len(logged[container]) >= MIN_FROM_ENTRIES:
            result[container] = round(median(newest(logged[container])))
    return result


def learned_factors(corrections: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    """Portion factor per food container from the kcal Mario corrected."""
    ratios: dict[str, list[tuple[float, float]]] = {c: [] for c in FOOD_CONTAINERS}
    for record in corrections:
        old, new = record["proposed"], record["confirmed"]
        container = canonical_unit(old["unit"])
        if container in ratios and canonical_unit(new["unit"]) == container and old["kcal"] > 0:
            ratios[container].append((stamp_of(record["ts"]), new["kcal"] / old["kcal"]))
    low, high = FACTOR_RANGE
    return {
        c: round(min(max(median(newest(r)), low), high), 2)
        for c, r in ratios.items()
        if len(r) >= MIN_FACTOR_CORRECTIONS
    }


def profile(
    settings: Mapping[str, Mapping[str, Any]],
    entries: Sequence[Mapping[str, Any]],
    corrections: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Known sizes per container; explicit settings win over learned values."""
    ml, factors = learned_ml(entries, corrections), learned_factors(corrections)
    result: dict[str, dict[str, Any]] = {}
    for container in CONTAINERS:
        explicit = settings.get(container, {})
        item: dict[str, Any] = {}
        if container in DRINK_CONTAINERS:
            if "ml" in explicit:
                item["ml"] = explicit["ml"]
            elif container in ml:
                item["ml"] = ml[container]
        if container in FOOD_CONTAINERS:
            if "factor" in explicit:
                item["factor"] = explicit["factor"]
            elif container in factors:
                item["factor"] = factors[container]
        if item:
            item["source"] = "explicit" if explicit else "learned"
            result[container] = item
    return result


def container_ml(known: Mapping[str, Mapping[str, Any]], unit: str, amount: float) -> int | None:
    """Millilitres of amount containers of this unit, when the size is known."""
    size = known.get(canonical_unit(unit), {}).get("ml")
    return round(amount * size) if size else None


def sentence(known: Mapping[str, Mapping[str, Any]]) -> str:
    """The sizes for the AI prompt; empty when none are known."""
    parts = []
    for container in DRINK_CONTAINERS:
        if "ml" in known.get(container, {}):
            what = f"about {known[container]['ml']} ml"
            parts.append(f"his {container} holds {what}" if not parts else f"his {container} {what}")
    for container in FOOD_CONTAINERS:
        if "factor" in known.get(container, {}):
            parts.append(f"his {container}s hold about {known[container]['factor']:g} of a standard portion")
    if not parts:
        return ""
    text = "; ".join(parts)
    return f"{text[0].upper()}{text[1:]}."


def short_list(known: Mapping[str, Mapping[str, Any]]) -> str:
    """The sizes for the agent text, e.g. "glass 350 ml, plate 0.8 of a standard portion"."""
    items = []
    for container in CONTAINERS:
        item = known.get(container)
        if not item:
            continue
        bits = []
        if "ml" in item:
            bits.append(f"{item['ml']} ml")
        if "factor" in item:
            bits.append(f"{item['factor']:g} of a standard portion")
        items.append(f"{container} {' and '.join(bits)}")
    return ", ".join(items)
