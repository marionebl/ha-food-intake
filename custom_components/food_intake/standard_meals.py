"""Standard meals: Mario's fixed sets of foods with amounts, named once and logged in one step. Pure functions."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

from . import foodkeys, meals as meal_gaps

ABOUT_MAX = 6
PROMPT_MAX = 10
PROMPT_LINE = 160
LEARNED = ("kcal", "protein_g", "water_ml", "color")
SUGGEST_DAYS = 30
SUGGEST_MIN_DAYS = 3
SUGGEST_MIN_ITEMS = 2
SUGGEST_SIMILAR = 0.75
SUGGEST_MAX = 2
NOTE_PREFIX = "standard meal:"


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


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    return len(a & b) / len(a | b)


def _key(entry: Mapping[str, Any]) -> str:
    return entry.get("food_key") or foodkeys.clean_key(entry["food"])


def suggestions(
    entries: Sequence[Mapping[str, Any]], meals: Mapping[str, Mapping[str, Any]], now: datetime
) -> list[dict[str, Any]]:
    """Sets of foods Mario logged as a similar meal on at least 3 days of the last 30 and that no standard meal covers."""
    cutoff = now - timedelta(days=SUGGEST_DAYS)
    by_day: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for entry in entries:
        ts = dt_util.parse_datetime(entry["ts"])
        if ts is not None and ts >= cutoff:
            by_day[dt_util.as_local(ts).date().isoformat()].append(entry)
    sittings: list[tuple[str, list[Mapping[str, Any]]]] = []
    for day, day_entries in by_day.items():
        groups: dict[str | None, list[Mapping[str, Any]]] = defaultdict(list)
        for entry_id, group_id in meal_gaps.assign(day_entries).items():
            groups[group_id].append(next(e for e in day_entries if e["id"] == entry_id))
        for group_id, group in groups.items():
            keys = {_key(e) for e in group}
            usable = (
                group_id is not None
                and len(keys) >= SUGGEST_MIN_ITEMS
                and not any(e.get("eating_out") or str(e.get("note", "")).startswith(NOTE_PREFIX) for e in group)
            )
            if usable:
                sittings.append((day, group))
    known = [frozenset(foodkeys.base_key(i["food"]) for i in m["items"]) for m in meals.values()]
    clusters: list[list[tuple[str, list[Mapping[str, Any]]]]] = []
    for sitting in sorted(sittings, key=lambda s: s[1][0]["ts"]):
        keys = frozenset(_key(e) for e in sitting[1])
        for cluster in clusters:
            if _jaccard(keys, frozenset(_key(e) for e in cluster[0][1])) >= SUGGEST_SIMILAR:
                cluster.append(sitting)
                break
        else:
            clusters.append([sitting])
    result = []
    for cluster in clusters:
        days = {day for day, _ in cluster}
        if len(days) < SUGGEST_MIN_DAYS:
            continue
        count: dict[str, int] = defaultdict(int)
        for _, group in cluster:
            for key in {_key(e) for e in group}:
                count[key] += 1
        core = {k for k, n in count.items() if n * 2 >= len(cluster)}
        if any(_jaccard(frozenset(core), k) >= SUGGEST_SIMILAR for k in known):
            continue
        latest = cluster[-1][1]
        items = [
            {"food": e["food"], "amount": e["amount"], "unit": e["unit"]} for e in latest if _key(e) in core
        ]
        result.append({"days": len(days), "items": items})
    return sorted(result, key=lambda r: r["days"], reverse=True)[:SUGGEST_MAX]


def suggest_text(candidates: Sequence[Mapping[str, Any]]) -> str:
    """Agent text asking to offer a standard meal; empty without candidates."""
    if not candidates:
        return ""
    lines = [
        f"{', '.join(item_text(i) for i in c['items'])} (on {c['days']} of the last {SUGGEST_DAYS} days)"
        for c in candidates
    ]
    return (
        "Mario logs these sets of foods often and has no standard meal for them. When he logs one, "
        "offer once to save it as a standard meal and ask for a name. Save it only after he agrees, "
        "and do not offer again if he declines: " + "; ".join(lines)
    )
