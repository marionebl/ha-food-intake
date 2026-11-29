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
MIN_FACTOR_CORRECTIONS = 3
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


def is_correction(record: Mapping[str, Any]) -> bool:
    """False for a clarification of what he eats; records without a kind are corrections."""
    return record.get("kind", "correction") == "correction"


def qualifies_for_factor(record: Mapping[str, Any]) -> bool:
    """A correction teaches a portion factor only for a food that kept its unit and kcal above 0."""
    old, new = record["proposed"], record["confirmed"]
    return (
        is_correction(record)
        and canonical_unit(old["unit"]) == canonical_unit(new["unit"])
        and old["kcal"] > 0
        and new["kcal"] > 0
        and (new["kcal"] != old["kcal"] or new["amount"] != old["amount"])
        and not record.get("drink")
    )


def _legacy(container: str, volume: bool) -> str:
    """A drink once stored on a plate is a glass."""
    return "glass" if container == "plate" and volume else container


def learned_ml(
    entries: Sequence[Mapping[str, Any]],
    corrections: Sequence[Mapping[str, Any]],
    since: Mapping[str, float] | None = None,
) -> dict[str, int]:
    """Volume per drink container: corrections to ml or l win over logged entries."""
    since = since or {}
    fixed: dict[str, list[tuple[float, float]]] = {c: [] for c in DRINK_CONTAINERS}
    logged: dict[str, list[tuple[float, float]]] = {c: [] for c in DRINK_CONTAINERS}
    for record in filter(is_correction, corrections):
        old, new = record["proposed"], record["confirmed"]
        factor = _ML.get(canonical_unit(new["unit"]))
        container = _legacy(canonical_unit(old["unit"]), factor is not None)
        when = stamp_of(record["ts"])
        if container in fixed and factor and old["amount"] > 0 and when > since.get(container, -1):
            fixed[container].append((when, new["amount"] * factor / old["amount"]))
    for entry in entries:
        container = _legacy(canonical_unit(entry["unit"]), entry["water_ml"] > 0)
        when = stamp_of(entry["ts"])
        if container in logged and entry["water_ml"] > 0 and entry["amount"] > 0 and when > since.get(container, -1):
            logged[container].append((when, entry["water_ml"] / entry["amount"]))
    result: dict[str, int] = {}
    for container in DRINK_CONTAINERS:
        if len(fixed[container]) >= MIN_FROM_CORRECTIONS:
            result[container] = round(median(newest(fixed[container])))
        elif len(logged[container]) >= MIN_FROM_ENTRIES:
            result[container] = round(median(newest(logged[container])))
    return result


def learned_factors(
    corrections: Sequence[Mapping[str, Any]], since: Mapping[str, float] | None = None
) -> dict[str, float]:
    """Portion factor per food container from the kcal Mario corrected."""
    since = since or {}
    ratios: dict[str, list[tuple[float, float]]] = {c: [] for c in FOOD_CONTAINERS}
    for record in corrections:
        old, new = record["proposed"], record["confirmed"]
        container = canonical_unit(old["unit"])
        when = stamp_of(record["ts"])
        if container in ratios and qualifies_for_factor(record) and when > since.get(container, -1):
            ratios[container].append((when, new["kcal"] / old["kcal"]))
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
    since = {c: stamp_of(s["since"]) for c, s in settings.items() if "since" in s}
    ml, factors = learned_ml(entries, corrections, since), learned_factors(corrections, since)
    result: dict[str, dict[str, Any]] = {}
    for container in CONTAINERS:
        explicit = {k: v for k, v in settings.get(container, {}).items() if k in ("ml", "factor")}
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
