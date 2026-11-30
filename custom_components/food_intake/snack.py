"""The evening snack idea: when it is wanted, the stock lines and the sentence. Pure functions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any

from homeassistant.util import dt as dt_util

from .const import SNACK_FROM_HOUR, SNACK_GAP, SNACK_TO_HOUR, STOCK_LINES_MAX
from .feedback import _kcal, spoken_text

MEASURES = frozenset(
    "gram grams kilogram kilograms millilitre millilitres litre litres slice slices piece pieces cup cups "
    "tablespoon tablespoons teaspoon teaspoons handful handfuls can cans pack packs".split()
)


def in_window(now: datetime) -> bool:
    """19:00 to 22:59 local time."""
    return SNACK_FROM_HOUR <= dt_util.as_local(now).hour <= SNACK_TO_HOUR


def wanted(status: Mapping[str, Any], now: datetime) -> bool:
    """In the evening window, not a fast day and far enough below the range."""
    return (
        in_window(now)
        and not status["fast_day"]
        and not status.get("sick_day")
        and status["range_low"] - status["eaten"] >= SNACK_GAP
    )


def stock_lines(items: Sequence[Mapping[str, Any]], today: date) -> list[str]:
    """Open stock items, newest first, without expired ones, as "Name: quantity (due date)"."""
    lines = []
    for item in reversed(items):
        due = _due(item.get("due"))
        if due is not None and due < today:
            continue
        line = str(item.get("summary", "")).strip()
        if not line:
            continue
        if description := str(item.get("description") or "").strip():
            line += f": {description}"
        if due is not None:
            line += f" (due {due.isoformat()})"
        lines.append(line)
    return lines[:STOCK_LINES_MAX]


def _due(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    if (parsed := dt_util.parse_datetime(value)) is not None:
        return dt_util.as_local(parsed).date()
    return dt_util.parse_date(value)


def _item_text(item: Mapping[str, Any]) -> str:
    """"250 g edamame" as "250 grams of edamame"."""
    text = spoken_text(item["name"])
    parts = text.split(" ", 2)
    if len(parts) == 3 and parts[1] in MEASURES and parts[2].split(" ")[0] != "of":
        return f"{parts[0]} {parts[1]} of {parts[2]}"
    return text


def _join(parts: Sequence[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def speech(idea: Mapping[str, Any], gap: int) -> str:
    """"You're 730 kilocalories under your range. A snack idea: ..., about 620 kilocalories.\""""
    items = _join([_item_text(i) for i in idea["items"]])
    return (
        f"You're {_kcal(gap)} under your range. A snack idea: {items}, "
        f"about {_kcal(idea['total_kcal'])}."
    )


def context_text(idea: Mapping[str, Any]) -> str:
    """The idea for the agent text, with the units as written."""
    items = _join([i["name"] for i in idea["items"]])
    return f"{items}, about {idea['total_kcal']} kcal"
