"""Custom foods taught from a label or a database product: matching, amounts, values. Pure functions."""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any

from . import containers, foodkeys

PER_100 = ("kcal", "protein_g", "carbs_g", "sugar_g", "fat_g", "sat_fat_g", "fiber_g", "salt_g")
SERVING_WORDS = frozenset({"serving", "servings", "portion", "portions", "pack", "packs", "packet", "packets"})
PIECE_WORDS = SERVING_WORDS | {"piece", "pieces", "pc", "pcs", ""}
WEIGHT = {"g": 1, "kg": 1000, "ml": 1, "l": 1000}
ABOUT_MAX = 8
_NAMES = {
    "protein": "protein_g", "carb": "carbs_g", "carbs": "carbs_g", "carbohydrate": "carbs_g",
    "carbohydrates": "carbs_g", "sugar": "sugar_g", "sugars": "sugar_g", "fat": "fat_g",
    "sat fat": "sat_fat_g", "saturated fat": "sat_fat_g", "saturates": "sat_fat_g",
    "fiber": "fiber_g", "fibre": "fiber_g", "salt": "salt_g",
}
_NUMBER = re.compile(r"\s*([A-Za-z_ ]+?)\s*[:=]?\s*(\d+(?:[.,]\d+)?)")
_SERVING = re.compile(r"(\d+(?:[.,]\d+)?)\s*(g|ml)\b", re.IGNORECASE)


def is_custom(item: Mapping[str, Any] | None) -> bool:
    return bool(item) and ("per_100" in item or "per_serving" in item)  # type: ignore[operator]


def customs(catalog: Mapping[str, Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    return {key: item for key, item in catalog.items() if is_custom(item)}


def find(food: str, ai_key: str | None, catalog: Mapping[str, Mapping[str, Any]]) -> str | None:
    """The key of the custom food a name or an AI key stands for, in the catalog's matching order."""
    key = foodkeys.resolve(ai_key, food, catalog)
    return key if is_custom(catalog.get(key)) else None


def full_per_100(values: Mapping[str, Any]) -> dict[str, float | None]:
    return {key: values.get(key) for key in PER_100}


def parse_nutrients(text: Any) -> dict[str, float]:
    """'protein 12; carbs 60.5' as {"protein_g": 12, "carbs_g": 60.5}; unreadable parts are left out."""
    found: dict[str, float] = {}
    for part in re.split(r"[;\n]", text if isinstance(text, str) else ""):
        match = _NUMBER.match(part)
        key = _NAMES.get(match[1].replace("_", " ").strip().lower()) if match else None
        if match and key:
            found[key] = float(match[2].replace(",", "."))
    return found


def parse_serving(text: Any) -> dict[str, Any] | None:
    match = _SERVING.search(text) if isinstance(text, str) else None
    return {"amount": float(match[1].replace(",", ".")), "unit": match[2].lower()} if match else None


def quantity(
    record: Mapping[str, Any], amount: float, unit: str, known: Mapping[str, Mapping[str, Any]]
) -> float | None:
    """Grams or millilitres (servings for a composite without a total); None when the AI must say."""
    word = containers.canonical_unit(unit)
    if "per_100" not in record:
        return amount if word in PIECE_WORDS else None
    if word in WEIGHT:
        return amount * WEIGHT[word]
    if word in SERVING_WORDS or (word in PIECE_WORDS and record.get("components")):
        serving = record.get("serving")
        return amount * serving["amount"] if serving else None
    size = known.get(word, {}).get("ml")
    return amount * size if size else None


def nutrition(record: Mapping[str, Any], q: float) -> dict[str, Any]:
    """The values of q grams or millilitres (servings for a per-serving record)."""
    base = record.get("per_100") or record["per_serving"]
    factor = q / 100 if "per_100" in record else q
    return {
        key: (round(base[key] * factor) if key == "kcal" else round(base[key] * factor, 1))
        if base.get(key) is not None else None
        for key in PER_100
    }


def view(key: str, record: Mapping[str, Any]) -> dict[str, Any]:
    return {"key": key, **record}


def short(key: str, record: Mapping[str, Any]) -> str:
    name = record.get("name") or key
    if "per_100" not in record:
        return f"{name} {record['per_serving']['kcal']:g} kcal per serving"
    per = "100 ml" if record.get("basis") == "ml" else "100 g"
    serving = record.get("serving")
    extra = f", serving {serving['amount']:g} {serving['unit']}" if serving else ""
    return f"{name} {record['per_100']['kcal']:g} kcal per {per}{extra}"


def about_text(catalog: Mapping[str, Mapping[str, Any]]) -> str:
    """One line for prompts and the agent text; empty without custom foods."""
    items = sorted(customs(catalog).items(), key=lambda kv: kv[1].get("updated", ""), reverse=True)
    return "Custom foods: " + "; ".join(short(k, r) for k, r in items[:ABOUT_MAX]) if items else ""
