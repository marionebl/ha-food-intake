"""Protein add-ons for low-protein meals and the shopping draft. Pure functions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
import re
from typing import Any

TARGET_G = 30  # protein a portion should reach
LOW_G = 25  # below this a meal is low in protein


@dataclass(frozen=True)
class AddOn:
    key: str
    name: str  # for speech
    name_de: str  # for the lists
    unit: str  # pcs or g
    step: int  # amounts are rounded up to this
    minimum: int
    kcal: float  # per piece, or per 100 g
    protein: float
    keywords: tuple[str, ...]


ADDONS = {
    a.key: a
    for a in (
        AddOn("eggs", "eggs", "Eier", "pcs", 1, 2, 78, 6.3, ("eier",)),
        AddOn("skyr", "skyr", "Skyr", "g", 50, 100, 63, 11, ("skyr",)),
        AddOn("quark", "quark", "Magerquark", "g", 50, 100, 67, 12, ("quark",)),
        AddOn("chicken breast", "chicken breast", "Hähnchenbrust", "g", 50, 100, 110, 23, ("hähnchen", "hühnchen", "chicken")),
        AddOn("tofu", "tofu", "Tofu", "g", 50, 100, 120, 12.5, ("tofu",)),
        AddOn("cottage cheese", "cottage cheese", "Hüttenkäse", "g", 50, 100, 98, 11, ("hüttenkäse", "cottage")),
    )
}
ORDER = tuple(ADDONS)


def add_on(addon: AddOn, gap_g: float) -> dict[str, Any]:
    """How much of an add-on covers a protein gap, and what that adds."""
    per_unit = addon.protein if addon.unit == "pcs" else addon.protein / 100
    amount = max(math.ceil(gap_g / per_unit / addon.step) * addon.step, addon.minimum)
    factor = amount if addon.unit == "pcs" else amount / 100
    return {
        "key": addon.key, "name": addon.name, "name_de": addon.name_de, "amount": amount, "unit": addon.unit,
        "kcal": round(addon.kcal * factor), "protein_g": round(addon.protein * factor, 1),
    }


def assign(proteins: Sequence[float]) -> list[dict[str, Any]]:
    """One add-on per low meal, in turn for variety, each sized to its protein gap."""
    return [add_on(ADDONS[ORDER[i % len(ORDER)]], max(TARGET_G - grams, 1)) for i, grams in enumerate(proteins)]


def totals(chosen: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    """Amount per add-on over the week."""
    result: dict[str, float] = {}
    for item in chosen:
        result[item["key"]] = result.get(item["key"], 0) + item["amount"]
    return result


def _amount(text: str, unit: str) -> float | None:
    if unit == "g":
        match = re.search(r"(\d+(?:[.,]\d+)?)\s*(kg|g)\b", text)
        return float(match[1].replace(",", ".")) * (1000 if match[2] == "kg" else 1) if match else None
    match = re.search(r"\b(\d+(?:[.,]\d+)?)\b", text)
    return float(match[1].replace(",", ".")) if match else None


def held(items: Sequence[Mapping[str, Any]], addon: AddOn) -> float | None:
    """What list items hold of an add-on in its unit: None if none mentions it, infinity if a quantity is missing."""
    total, found = 0.0, False
    for item in items:
        text = f"{item.get('summary', '')} {item.get('description') or ''}".lower()
        if not any(word in text for word in addon.keywords):
            continue
        found = True
        amount = _amount(text, addon.unit)
        total = math.inf if amount is None else total + amount
    return total if found else None


def draft(
    needed: Mapping[str, float], stock: Sequence[Mapping[str, Any]], listed: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """What to buy: the week's need minus the stock and the open shopping list."""
    result = []
    for key, need in needed.items():
        addon = ADDONS[key]
        in_stock, on_list = held(stock, addon), held(listed, addon)
        remaining = need - (in_stock or 0) - (on_list or 0)
        if remaining > 0:
            result.append({
                "key": key, "name": addon.name_de, "amount": round(remaining, 1) if addon.unit == "g" else math.ceil(remaining),
                "unit": addon.unit, "needed": need, "in_stock": in_stock, "on_list": on_list,
            })
    return result
