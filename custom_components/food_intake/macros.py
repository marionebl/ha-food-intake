"""Macro split of logged entries against protein-rich target ranges. Pure functions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

KEYS = ("protein_g", "carbs_g", "fat_g")
KCAL_PER_G = {"protein_g": 4, "carbs_g": 4, "fat_g": 9}
# Share of the energy in macros, protein-rich: low and high in percent.
TARGETS = {"protein_g": (30, 40), "carbs_g": (30, 40), "fat_g": (25, 35)}


def has_macros(entry: Mapping[str, Any]) -> bool:
    return all(entry.get(k) is not None for k in KEYS)


def needs_estimate(entry: Mapping[str, Any]) -> bool:
    """An entry with energy and no full macro set; water and zero-kcal entries need none."""
    return entry["kcal"] > 0 and not has_macros(entry)


def zero_macros(entry: Mapping[str, Any]) -> bool:
    return entry["kcal"] == 0 and not has_macros(entry)


def _position(share: float, low: int, high: int) -> str:
    return "below" if share < low else "above" if share > high else "within"


def split(entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Grams, energy share and target position of the entries; entries without macros are counted."""
    counted = [e for e in entries if has_macros(e)]
    grams = {k: round(sum(e[k] for e in counted), 1) for k in KEYS}
    energy = {k: grams[k] * KCAL_PER_G[k] for k in KEYS}
    total = sum(energy.values())
    result: dict[str, Any] = {
        "grams": grams,
        "kcal_from_macros": round(total),
        "entries_counted": len(counted),
        "entries_missing": sum(1 for e in entries if e["kcal"] > 0 and not has_macros(e)),
        "targets_pct": {k: list(v) for k, v in TARGETS.items()},
    }
    shares = {k: round(energy[k] * 100 / total) if total else 0 for k in KEYS}
    result["share_pct"] = shares
    result["position"] = {k: _position(shares[k], *TARGETS[k]) if total else "none" for k in KEYS}
    return result


def speech(day: str, data: Mapping[str, Any]) -> str:
    """One sentence for the agent; units as words."""
    g, s = data["grams"], data["share_pct"]
    if not data["entries_counted"]:
        return f"No macros for {day} yet."
    text = (
        f"{day}: {g['protein_g']:g} grams of protein ({s['protein_g']} percent), "
        f"{g['carbs_g']:g} grams of carbs ({s['carbs_g']} percent), "
        f"{g['fat_g']:g} grams of fat ({s['fat_g']} percent)."
    )
    names = {"protein_g": "protein", "carbs_g": "carbs", "fat_g": "fat"}
    off = [f"{names[k]} {data['position'][k]}" for k in KEYS if data["position"][k] != "within"]
    text += f" Outside the target: {', '.join(off)}." if off else " All within the target ranges."
    if data["entries_missing"]:
        text += f" {data['entries_missing']} entries have no estimate yet."
    return text
