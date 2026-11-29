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
PROMPT_MAX = 15
PROMPT_LINE = 120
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


def prompt_text(catalog: Mapping[str, Mapping[str, Any]]) -> str:
    """The custom foods for the photo prompt, at most 15 lines of 120 characters; empty without any."""
    items = sorted(customs(catalog).items(), key=lambda kv: kv[1].get("updated", ""), reverse=True)[:PROMPT_MAX]
    if not items:
        return ""
    lines = []
    for key, record in items:
        look = f", {record['visual_description']}" if record.get("visual_description") else ""
        lines.append(f"- {key}: {record.get('name') or key}{look}"[:PROMPT_LINE])
    return (
        "Custom foods (when the dish is one of them, write food_key as its key, then | and a look "
        "of the dish under 120 characters):\n" + "\n".join(lines)
    )


def about_text(catalog: Mapping[str, Mapping[str, Any]]) -> str:
    """One line for prompts and the agent text; empty without custom foods."""
    items = sorted(customs(catalog).items(), key=lambda kv: kv[1].get("updated", ""), reverse=True)
    return "Custom foods: " + "; ".join(short(k, r) for k, r in items[:ABOUT_MAX]) if items else ""


def _off_values(comp: Mapping[str, Any]) -> Mapping[str, Any]:
    return {"per_100": comp["per_100"]}


def _measure(comp: Mapping[str, Any], catalog: Mapping[str, Mapping[str, Any]]) -> tuple[dict[str, Any], float | None]:
    """Values and grams or millilitres of one component; ValueError says why it cannot be measured."""
    amount, unit = comp["amount"], comp["unit"]
    if comp["ref_type"] == "custom":
        record = catalog.get(comp["ref"])
        if not is_custom(record):
            raise ValueError(f"Unknown custom food {comp['ref']}")
        assert record is not None
        q = quantity(record, amount, "serving" if unit == "piece" else unit, {})
        if q is None:
            raise ValueError(f"I can't measure {comp['name']} in {unit}")
        return nutrition(record, q), q if "per_100" in record else None
    if unit in ("g", "ml"):
        q = amount
    elif comp.get("serving_g"):
        q = amount * comp["serving_g"]
    else:
        raise ValueError(f"{comp['name']} has no serving size; give grams or millilitres")
    return nutrition(_off_values(comp), q), q


def composite_values(components: list[Mapping[str, Any]], catalog: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Per-serving totals of the components and their weight when every one has a weight."""
    parts = [_measure(c, catalog) for c in components]
    totals: dict[str, Any] = {}
    for key in PER_100:
        known = [values[key] for values, _ in parts if values[key] is not None]
        totals[key] = (round(sum(known)) if key == "kcal" else round(sum(known), 1)) if known else None
    grams = [q for _, q in parts]
    return {"per_serving": totals, "weight": None if None in grams else round(sum(grams), 1)}


def reaches(catalog: Mapping[str, Mapping[str, Any]], start: str, target: str, seen: set[str] | None = None) -> bool:
    """True when the custom food start is, or contains at any depth, the food target."""
    seen = seen if seen is not None else set()
    if start == target:
        return True
    if start in seen:
        return False
    seen.add(start)
    return any(
        c["ref_type"] == "custom" and reaches(catalog, c["ref"], target, seen)
        for c in catalog.get(start, {}).get("components", [])
    )


def _apply_total(record: dict[str, Any]) -> None:
    total = record.get("total")
    if total:
        record["per_100"] = {
            key: None if value is None else round(value * 100 / total["amount"], 1)
            for key, value in record["per_serving"].items()
        }
        record["basis"] = total["unit"]
        record["serving"] = {"amount": total["amount"], "unit": total["unit"]}
    else:
        record.pop("per_100", None)
        record["serving"] = None


def recompute(catalog: Mapping[str, dict[str, Any]]) -> None:
    """Totals of every composite, components first; one that cannot be measured keeps its old totals."""
    done: set[str] = set()

    def one(key: str) -> None:
        if key in done:
            return
        done.add(key)
        record = catalog[key]
        for comp in record["components"]:
            if comp["ref_type"] == "custom" and catalog.get(comp["ref"], {}).get("components"):
                one(comp["ref"])
        try:
            values = composite_values(record["components"], catalog)
        except ValueError:
            return
        record.update(values)
        _apply_total(record)

    for key in [k for k, v in catalog.items() if v.get("components")]:
        one(key)
