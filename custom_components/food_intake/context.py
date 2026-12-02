"""Context texts about Mario's eating for the AI estimates and the voice agent. Pure functions."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from statistics import median
from typing import Any

from homeassistant.util import dt as dt_util

from . import containers
from .suggest import normalise_food

FOODS_WINDOW_DAYS = 30
FREQUENT_LIMIT = 15
MIN_COUNT = 2
CORRECTIONS_IN_BLOCK = 10
BLOCK_MAX = 1500
AGENT_MAX = 1200
# Extra room when standard meals are listed.
STANDARD_ROOM = 500
AGENT_FOODS = 8
# (entries of today, frequent foods) to try until the agent text fits.
AGENT_SIZES = ((12, AGENT_FOODS), (8, 6), (5, 4), (3, 3), (2, 0))


def frequent_foods(
    entries: Sequence[Mapping[str, Any]], now: datetime, limit: int = FREQUENT_LIMIT
) -> list[dict[str, Any]]:
    """Foods eaten at least twice in the last 30 days with their typical amount and kcal."""
    cutoff = now - timedelta(days=FOODS_WINDOW_DAYS)
    groups: dict[str, list[tuple[datetime, Mapping[str, Any]]]] = defaultdict(list)
    for entry in entries:
        ts = dt_util.parse_datetime(entry["ts"])
        if ts is not None and ts >= cutoff:
            groups[entry.get("food_key") or normalise_food(entry["food"])].append((ts, entry))
    foods = []
    for key, items in groups.items():
        if len(items) < MIN_COUNT:
            continue
        items.sort(key=lambda item: item[0], reverse=True)  # newest first
        units = {entry["unit"].strip().lower() for _, entry in items}
        one_unit = len(units) == 1
        foods.append(
            (
                len(items),
                items[0][0],
                {
                    "food": key[:1].upper() + key[1:],
                    "count": len(items),
                    "amount": median(entry["amount"] for _, entry in items) if one_unit else None,
                    "unit": items[0][1]["unit"] if one_unit else None,
                    "kcal": round(median(entry["kcal"] for _, entry in items)),
                },
            )
        )
    foods.sort(key=lambda f: (f[0], f[1]), reverse=True)
    return [food for _, _, food in foods[:limit]]


def _side(item: Mapping[str, Any]) -> str:
    return f"{item['food']} ({item['amount']:g} {item['unit']}, {item['kcal']} kcal)"


def eating_block(
    foods: Sequence[Mapping[str, Any]], corrections: Sequence[Mapping[str, Any]]
) -> str:
    """A short text for the AI prompt; empty without history. At most BLOCK_MAX characters."""
    corrections = [c for c in corrections if containers.is_correction(c)]
    if not foods and not corrections:
        return ""
    header = "About Mario's eating:"
    lines = [
        f"- proposed {_side(c['proposed'])}, he confirmed {_side(c['confirmed'])}"
        for c in reversed(corrections[-CORRECTIONS_IN_BLOCK:])
    ]
    fixed = "\n".join(["Earlier corrections (newest first):", *lines]) if lines else ""
    while lines and len(header) + len(fixed) + 2 > BLOCK_MAX:
        lines.pop()  # the oldest of the ten
        fixed = "\n".join(["Earlier corrections (newest first):", *lines]) if lines else ""
    room = BLOCK_MAX - len(header) - len(fixed) - 4
    chosen: list[str] = []
    used = len("Frequent foods (last 30 days):")
    for food in foods:
        usual = f"usually {food['amount']:g} {food['unit']}, " if food["unit"] else ""
        line = f"- {food['food']}: {usual}{food['kcal']} kcal per entry"
        if used + len(line) + 1 > room:
            break
        chosen.append(line)
        used += len(line) + 1
    parts = [header]
    if chosen:
        parts.append("\n".join(["Frequent foods (last 30 days):", *chosen]))
    if fixed:
        parts.append(fixed)
    return "\n".join(parts)


def _ago(minutes: int) -> str:
    return f"{minutes} {'minute' if minutes == 1 else 'minutes'} ago"


def _agent_text(
    status: Mapping[str, Any],
    foods: Sequence[Mapping[str, Any]],
    now: datetime,
    entries_shown: int,
    foods_shown: int,
    vessels: str = "",
    snack: str = "",
    custom: str = "",
    meals: str = "",
    standard: str = "",
) -> str:
    parts = []
    pending = status["pending"]
    if pending:
        items = []
        for p in pending:
            minutes = max(0, int((now - dt_util.parse_datetime(p["ts"])).total_seconds() // 60))  # type: ignore[operator]
            if p.get("kind") == "vessel_weight":
                items.append(f"empty weight of {p['food']}, {p['empty_g']} g, {_ago(minutes)}")
            else:
                items.append(f"{p['food']}, {p['amount']:g} {p['unit']}, {p['kcal']} kcal, {_ago(minutes)}")
        parts.append("Open proposals: " + "; ".join(items) + ".")
    else:
        parts.append("No open proposals.")
    today = status["entries"][-entries_shown:]
    if today:
        shown = [
            f"{dt_util.as_local(dt_util.parse_datetime(e['ts'])).strftime('%H:%M')} {e['food']} {e['kcal']} kcal"  # type: ignore[arg-type]
            for e in today
        ]
        parts.append("Today: " + "; ".join(shown) + ".")
    else:
        parts.append("Nothing logged today.")
    parts.append(f"Water today: {status['water_ml']} ml, {status['water_left_ml']} ml left.")
    if status.get("containers"):
        parts.append(f"Containers: {containers.short_list(status['containers'])}.")
    if vessels:
        parts.append(f"Vessels: {vessels}.")
    if snack:
        parts.append(f"Snack idea: {snack}.")
    if meals:
        parts.append(f"Meal ideas: {meals}.")
    if status.get("sick_day"):
        parts.append("Today is a sick day.")
    elif status["fast_day"]:
        parts.append("Today is a fasting day.")
    elif status["eaten"] > status["range_high"]:
        parts.append(f"Over the range by {status['eaten'] - status['range_high']} kcal.")
    else:
        parts.append(
            f"Room left in the range: {status['to_range_low']} to {status['to_range_high']} kcal."
        )
    if standard and foods_shown:
        parts.append(f"{standard}.")
    if custom and foods_shown:
        parts.append(f"{custom}.")
    if foods and foods_shown:
        shown = [
            f"{f['food']} ({f'{f['amount']:g} {f['unit']}, ' if f['unit'] else ''}{f['kcal']} kcal)"
            for f in foods[:foods_shown]
        ]
        parts.append("Frequent foods: " + ", ".join(shown) + ".")
    return " ".join(parts)


def agent_text(
    status: Mapping[str, Any],
    foods: Sequence[Mapping[str, Any]],
    now: datetime,
    vessels: str = "",
    snack: str = "",
    custom: str = "",
    meals: str = "",
    standard: str = "",
) -> str:
    """Plain English state for the voice agent's prompt, under AGENT_MAX characters."""
    text = ""
    limit = AGENT_MAX + (STANDARD_ROOM if standard else 0)
    for entries_shown, foods_shown in AGENT_SIZES:
        text = _agent_text(status, foods, now, entries_shown, foods_shown, vessels, snack, custom, meals, standard)
        if len(text) < limit:
            return text
    return text[: limit - 1]
