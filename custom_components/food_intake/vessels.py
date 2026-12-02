"""Mario's own plates, glasses, cups and bowls: registry, learning and prompt text. Pure functions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from statistics import median
from typing import Any
import uuid

from .containers import (
    CONTAINERS,
    DRINK_CONTAINERS,
    FACTOR_RANGE,
    LEARN_NEWEST,
    MIN_FACTOR_CORRECTIONS,
    MIN_FROM_CORRECTIONS,
    MIN_FROM_ENTRIES,
    canonical_unit,
    is_correction,
    qualifies_for_factor,
    newest,
    stamp_of,
)

VESSEL_TYPES = CONTAINERS
PROMPT_MAX = 12
DESCRIPTION_MAX = 160
PHOTOS_KEEP = 3
SUMMARY_MAX = 3
NAMED_MAX = 8
WELL_KNOWN = 3
FIELDS = ("volume_ml", "content_g", "empty_g", "portion_factor")
CREATE_CONFIDENCE = ("high", "medium")
_ML = {"ml": 1, "l": 1000}
_GRAMS = {"g": 1, "kg": 1000}


def create(vessel_type: str, description: str, now: str, photo: str) -> dict[str, Any]:
    """A new registry record seen once."""
    return {
        "id": uuid.uuid4().hex[:8],
        "type": vessel_type,
        "description": description.strip()[:DESCRIPTION_MAX],
        "first_seen": now,
        "last_seen": now,
        "seen_count": 1,
        "photos": [photo],
    }


def normal(name: str) -> str:
    return " ".join(name.casefold().split())


def find(registry: Mapping[str, Mapping[str, Any]], ref: str) -> str | None:
    """The id of a vessel given by id or by name (case and spacing ignored)."""
    if ref in registry:
        return ref
    wanted = normal(ref)
    return next((k for k, v in registry.items() if v.get("name") and normal(v["name"]) == wanted), None)


def touch(vessel: dict[str, Any], now: str, photo: str) -> None:
    """Note one more sighting."""
    vessel["seen_count"] = vessel.get("seen_count", 0) + 1
    vessel["last_seen"] = now
    vessel["photos"] = [*vessel.get("photos", []), photo][-PHOTOS_KEEP:]


def _median(samples: list[tuple[float, float]]) -> float:
    return median(newest(samples))


def _pick(
    fixed: list[tuple[float, float]], logged: list[tuple[float, float]]
) -> tuple[float, int] | None:
    """Corrections win over entries; None when there are too few samples."""
    if len(fixed) >= MIN_FROM_CORRECTIONS:
        return _median(fixed), min(len(fixed), LEARN_NEWEST)
    if len(logged) >= MIN_FROM_ENTRIES:
        return _median(logged), min(len(logged), LEARN_NEWEST)
    return None


def learned(
    vessel_id: str, entries: Sequence[Mapping[str, Any]], corrections: Sequence[Mapping[str, Any]]
) -> dict[str, tuple[float, int]]:
    """Learned values of one vessel as {field: (value, samples)}."""
    vol_fixed: list[tuple[float, float]] = []
    vol_logged: list[tuple[float, float]] = []
    gram_fixed: list[tuple[float, float]] = []
    gram_logged: list[tuple[float, float]] = []
    ratios: list[tuple[float, float]] = []
    for record in corrections:
        if record.get("vessel_id") != vessel_id or not is_correction(record):
            continue
        old, new, when = record["proposed"], record["confirmed"], stamp_of(record["ts"])
        old_unit, new_unit = canonical_unit(old["unit"]), canonical_unit(new["unit"])
        if old_unit in DRINK_CONTAINERS and new_unit in _ML and old["amount"] > 0:
            vol_fixed.append((when, new["amount"] * _ML[new_unit] / old["amount"]))
        if new_unit in _GRAMS:
            gram_fixed.append((when, new["amount"] * _GRAMS[new_unit]))
        if qualifies_for_factor(record):
            ratios.append((when, new["kcal"] / old["kcal"]))
    for entry in entries:
        if entry.get("vessel_id") != vessel_id:
            continue
        unit, when = canonical_unit(entry["unit"]), stamp_of(entry["ts"])
        if unit in DRINK_CONTAINERS and entry["water_ml"] > 0 and entry["amount"] > 0:
            vol_logged.append((when, entry["water_ml"] / entry["amount"]))
        if unit in _GRAMS and entry["amount"] > 0:
            gram_logged.append((when, entry["amount"] * _GRAMS[unit]))
    result: dict[str, tuple[float, int]] = {}
    if picked := _pick(vol_fixed, vol_logged):
        result["volume_ml"] = (round(picked[0]), picked[1])
    if picked := _pick(gram_fixed, gram_logged):
        result["content_g"] = (round(picked[0]), picked[1])
    if len(ratios) >= MIN_FACTOR_CORRECTIONS:
        low, high = FACTOR_RANGE
        result["portion_factor"] = (
            round(min(max(_median(ratios), low), high), 2),
            min(len(ratios), LEARN_NEWEST),
        )
    return result


def describe(
    vessel: Mapping[str, Any],
    entries: Sequence[Mapping[str, Any]],
    corrections: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """A registry record with its values: explicit ones win over learned ones."""
    found = learned(vessel["id"], entries, corrections)
    explicit = vessel.get("set", {})
    item: dict[str, Any] = {
        "id": vessel["id"],
        "type": vessel["type"],
        "name": vessel.get("name"),
        "description": vessel["description"],
        "first_seen": vessel["first_seen"],
        "last_seen": vessel["last_seen"],
        "seen_count": vessel["seen_count"],
        "photos": list(vessel.get("photos", [])),
    }
    for field in FIELDS:
        samples = found.get(field, (0, 0))[1]
        if field in explicit:
            item[field] = {"value": explicit[field], "source": "explicit", "samples": samples}
        elif field in found:
            item[field] = {"value": found[field][0], "source": "learned", "samples": samples}
        else:
            item[field] = None
    return item


def pick_ml(
    vessel: Mapping[str, Any] | None, known: Mapping[str, Mapping[str, Any]], unit: str
) -> int | None:
    """Millilitres of one container: the vessel's value, else the type's, else unknown."""
    if vessel and vessel.get("volume_ml"):
        return int(vessel["volume_ml"]["value"])
    return known.get(canonical_unit(unit), {}).get("ml")


def prompt_text(registry: Mapping[str, Mapping[str, Any]]) -> str:
    """The known vessels for the photo prompt: the 12 most seen, short."""
    ranked = sorted(
        registry.values(),
        key=lambda v: (bool(v.get("name")), v["seen_count"], v["last_seen"]),
        reverse=True,
    )[:PROMPT_MAX]
    if not ranked:
        return ""
    lines = []
    for vessel in ranked:
        name = f' "{vessel["name"]}"' if vessel.get("name") else ""
        lines.append(f"- {vessel['id']}: {vessel['type']}{name}, {vessel['description'][:DESCRIPTION_MAX]}")
    return "Known vessels, most seen first:\n" + "\n".join(lines)


def summary(described: Sequence[Mapping[str, Any]]) -> str:
    """Named or well-known vessels with their sizes for the agent text; empty when none."""
    named = [v for v in described if v["name"]]
    named.sort(key=lambda v: v["seen_count"], reverse=True)
    known = [v for v in described if not v["name"] and v["seen_count"] >= WELL_KNOWN]
    known.sort(key=lambda v: v["seen_count"], reverse=True)
    parts = []
    for vessel in [*named[:NAMED_MAX], *known[: max(0, SUMMARY_MAX - len(named))]]:
        bits = [vessel["name"] or vessel["description"][:30]]
        if vessel["volume_ml"]:
            bits.append(f"{vessel['volume_ml']['value']} ml")
        if vessel["content_g"]:
            bits.append(f"{vessel['content_g']['value']} g")
        if vessel["empty_g"]:
            bits.append(f"{vessel['empty_g']['value']} g empty")
        parts.append(" ".join(bits))
    return ", ".join(parts)


def merge(source: dict[str, Any], target: dict[str, Any]) -> None:
    """Fold the source record into the target; the target's own values win."""
    target["seen_count"] = target["seen_count"] + source["seen_count"]
    target["first_seen"] = min(target["first_seen"], source["first_seen"])
    older, newer = (
        (source, target) if source["last_seen"] <= target["last_seen"] else (target, source)
    )
    target["photos"] = [*older.get("photos", []), *newer.get("photos", [])][-PHOTOS_KEEP:]
    target["last_seen"] = max(target["last_seen"], source["last_seen"])
    if source.get("name") and not target.get("name"):
        target["name"] = source["name"]
    target["set"] = {**source.get("set", {}), **target.get("set", {})}
