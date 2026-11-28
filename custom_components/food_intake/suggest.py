"""Meal suggestions from the user's own history. Pure functions."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Sequence
from datetime import datetime, timedelta
from statistics import median
from typing import Any
import re

from homeassistant.util import dt as dt_util

from .days import day_of

HISTORY_DAYS = 60
LOW_REMAINING_KCAL = 150
COLOR_WEIGHT = {"green": 1.0, "yellow": 0.8, "orange": 0.5}

_BANDS = ((6, 11, "06-11"), (11, 15, "11-15"), (15, 18, "15-18"), (18, 23, "18-23"))


def normalise_food(name: str) -> str:
    """Lowercase, drop punctuation and collapse whitespace."""
    return " ".join(re.sub(r"[^\w\s]", " ", name.lower()).split())


def time_band(ts: datetime) -> str:
    """Name of the time-of-day band of a timestamp (local time)."""
    hour = dt_util.as_local(ts).hour
    for first, last, name in _BANDS:
        if first <= hour < last:
            return name
    return "other"


def suggest(
    entries: Sequence[dict[str, Any]],
    remaining: float,
    now: datetime,
    limit: int = 3,
    exclude_orange: bool = False,
    exclude_foods: Collection[str] = (),
    skip_today: bool = True,
) -> list[dict[str, Any]]:
    """Top foods that fit the remaining kcal and are usual for this time of day.

    Foods already eaten today (if skip_today) and exclude_foods (normalised names)
    are skipped; orange ones too if asked.
    """
    if remaining <= 0:
        return []
    cutoff = now - timedelta(days=HISTORY_DAYS)
    band = time_band(now)
    today = day_of(now)
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    eaten_today: set[str] = set()
    for entry in entries:
        ts = dt_util.parse_datetime(entry["ts"])
        if ts is None or ts < cutoff:
            continue
        if skip_today and day_of(ts) == today:
            eaten_today.add(normalise_food(entry["food"]))
        groups[normalise_food(entry["food"])].append({**entry, "_ts": ts})

    scored = []
    for name, group in groups.items():
        if name in eaten_today or name in exclude_foods:
            continue
        typical_kcal = round(median(e["kcal"] for e in group))
        if typical_kcal > remaining:
            continue
        in_band = sum(1 for e in group if time_band(e["_ts"]) == band)
        color = Counter(e["color"] for e in group).most_common(1)[0][0]
        if in_band == 0 or (remaining <= LOW_REMAINING_KCAL and color != "green"):
            continue
        if exclude_orange and color == "orange":
            continue
        scored.append(
            (
                -in_band * COLOR_WEIGHT[color],
                name,
                {
                    "food": group[-1]["food"],
                    "typical_amount": median(e["amount"] for e in group),
                    "typical_unit": Counter(e["unit"] for e in group).most_common(1)[0][0],
                    "typical_kcal": typical_kcal,
                    "color": color,
                },
            )
        )
    scored.sort(key=lambda s: (s[0], s[1]))
    return [item for _, _, item in scored[:limit]]


def lighter_swap(
    entries: Sequence[dict[str, Any]], entry: dict[str, Any], now: datetime
) -> dict[str, Any] | None:
    """A lighter green (else yellow) food he usually eats in the entry's time band."""
    ranked = suggest(
        entries,
        entry["kcal"] - 1,
        dt_util.parse_datetime(entry["ts"]) or now,
        limit=len(entries),
        exclude_orange=True,
        exclude_foods={normalise_food(entry["food"])},
        skip_today=False,
    )
    for color in ("green", "yellow"):
        for item in ranked:
            if item["color"] == color:
                return item
    return None
