"""Standard meals: Mario's fixed sets of foods with amounts, named once and logged in one step. Pure functions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from . import foodkeys

ABOUT_MAX = 6
PROMPT_MAX = 10
PROMPT_LINE = 160
LEARNED = ("kcal", "protein_g", "water_ml", "color")


def find(name: str, meals: Mapping[str, Mapping[str, Any]]) -> str | None:
    """The key of the meal a spoken name stands for (key, name or alias, singular and plural alike)."""
    cleaned = foodkeys.clean_key(name)
    wanted = {cleaned, foodkeys.base_key(cleaned)}
    for key, meal in meals.items():
        names = {key, meal["name"], *meal.get("aliases", [])}
        if wanted & {foodkeys.clean_key(n) for n in names} or wanted & {foodkeys.base_key(n) for n in names}:
            return key
    return None


def item_text(item: Mapping[str, Any]) -> str:
    return f"{item['amount']:g} {item['unit']} {item['food']}"


def items_text(meal: Mapping[str, Any]) -> str:
    return ", ".join(item_text(i) for i in meal["items"])


def view(key: str, meal: Mapping[str, Any]) -> dict[str, Any]:
    known = [i["kcal"] for i in meal["items"] if i.get("kcal") is not None]
    complete = len(known) == len(meal["items"])
    return {"key": key, **meal, "kcal": sum(known) if complete else None}


def _newest(meals: Mapping[str, Mapping[str, Any]]) -> list[tuple[str, Mapping[str, Any]]]:
    return sorted(meals.items(), key=lambda kv: kv[1].get("updated", ""), reverse=True)


def about_text(meals: Mapping[str, Mapping[str, Any]]) -> str:
    """One line for the agent text and the estimates; empty without meals."""
    if not meals:
        return ""
    lines = [f"{m['name']} ({items_text(m)})" for _, m in _newest(meals)[:ABOUT_MAX]]
    return (
        "Standard meals, fixed sets Mario eats often (when he says he had one, or the food matches "
        "its items, log the meal in one step with the standard meal tool instead of single foods): "
        + "; ".join(lines)
    )


def prompt_text(meals: Mapping[str, Mapping[str, Any]]) -> str:
    """The standard meals for the photo prompt; empty without meals."""
    if not meals:
        return ""
    lines = []
    for key, meal in _newest(meals)[:PROMPT_MAX]:
        look = f", {meal['visual_description']}" if meal.get("visual_description") else ""
        lines.append(f"- {key}: {meal['name']} ({items_text(meal)}){look}"[:PROMPT_LINE])
    return (
        "Standard meals (when the plate shows all or most of one of them, write food_key as "
        "meal:<key>, then | and a look of the plate under 120 characters):\n" + "\n".join(lines)
    )


def clean_items(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Items with name, amount and unit; learned values are kept only when given."""
    result = []
    for item in items:
        record: dict[str, Any] = {
            "food": item["food"].strip(),
            "amount": float(item.get("amount", 1)),
            "unit": (item.get("unit") or "portion").strip(),
        }
        record.update({k: item[k] for k in LEARNED if item.get(k) is not None})
        result.append(record)
    return result
