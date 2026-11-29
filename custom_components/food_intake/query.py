"""Questions about the logged entries: grouping, filtering and a per-food report. Pure functions."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from homeassistant.util import dt as dt_util

from .containers import CONTAINERS, canonical_unit
from .days import day_of
from .suggest import normalise_food

GROUPS = ("food", "meal", "day", "weekday", "hour", "color", "source", "container", "vessel")
METRICS = ("count", "kcal", "water_ml", "amount", "days", "meals")
SORTS = (
    "count", "kcal_total", "kcal_avg", "water_ml_total", "amount_avg", "days", "meals",
    "first", "last", "group",
)
DEFAULT_METRICS = ("count", "kcal", "water_ml", "amount", "days")
DEFAULT_LIMIT = 20
LAST_ENTRIES = 10
COMPANIONS = 10
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_COLUMNS = {
    "count": ("count",),
    "kcal": ("kcal_total", "kcal_avg"),
    "water_ml": ("water_ml_total",),
    "amount": ("amount_avg",),
    "days": ("days",),
    "meals": ("meals",),
}


class _Row:
    """One entry with its parsed time and tracker day."""

    __slots__ = ("entry", "ts", "day")

    def __init__(self, entry: Mapping[str, Any]) -> None:
        parsed = dt_util.parse_datetime(entry["ts"])
        assert parsed is not None
        self.entry, self.ts, self.day = entry, parsed, day_of(parsed)


def _within(entries: Sequence[Mapping[str, Any]], start: date, end: date) -> list[_Row]:
    rows = [_Row(e) for e in entries]
    return [r for r in rows if start <= r.day <= end]


def _key(entry: Mapping[str, Any]) -> str:
    return entry.get("food_key") or normalise_food(entry["food"])


def _group_value(row: _Row, group: str) -> Any:
    entry = row.entry
    if group == "food":
        return _key(entry)
    if group == "meal":
        return entry.get("meal_id")
    if group == "day":
        return row.day.isoformat()
    if group == "weekday":
        return WEEKDAYS[row.day.weekday()]
    if group == "hour":
        return dt_util.as_local(row.ts).hour
    if group == "container":
        unit = canonical_unit(entry["unit"])
        return unit if unit in CONTAINERS else None
    if group == "vessel":
        return entry.get("vessel_id")
    return entry[group]  # color, source


def _meals(rows: Sequence[_Row]) -> set[str]:
    return {r.entry["meal_id"] for r in rows if r.entry.get("meal_id")}


def _amount_avg(rows: Sequence[_Row]) -> float | dict[str, float]:
    """The average amount, or one average per unit when the units differ."""
    per_unit: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        per_unit[r.entry["unit"].strip().lower()].append(r.entry["amount"])
    averages = {u: round(sum(a) / len(a), 2) for u, a in per_unit.items()}
    if len(averages) == 1:
        return next(iter(averages.values()))
    return averages


def _amount_sum(rows: Sequence[_Row]) -> float | dict[str, float]:
    per_unit: dict[str, float] = defaultdict(float)
    for r in rows:
        per_unit[r.entry["unit"].strip().lower()] += r.entry["amount"]
    totals = {u: round(a, 2) for u, a in per_unit.items()}
    return next(iter(totals.values())) if len(totals) == 1 else (totals or 0)


def _aggregate(rows: Sequence[_Row]) -> dict[str, Any]:
    count = len(rows)
    kcal = sum(r.entry["kcal"] for r in rows)
    return {
        "count": count,
        "kcal_total": kcal,
        "kcal_avg": round(kcal / count) if count else 0,
        "water_ml_total": sum(r.entry["water_ml"] for r in rows),
        "amount_avg": _amount_avg(rows) if count else 0,
        "days": len({r.day for r in rows}),
        "meals": len(_meals(rows)),
        "first": min((r.ts for r in rows), default=None),
        "last": max((r.ts for r in rows), default=None),
    }


def _sortable(value: Any) -> Any:
    """Per-unit averages sort by their largest value."""
    return max(value.values()) if isinstance(value, dict) else value


def run(
    entries: Sequence[Mapping[str, Any]],
    *,
    start: date,
    end: date,
    food_keys: Sequence[str] | None = None,
    color: str | None = None,
    source: str | None = None,
    meal_with: str | None = None,
    group_by: Sequence[str] = ("food",),
    metrics: Sequence[str] = DEFAULT_METRICS,
    sort: str = "count",
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Group the entries of a date range; returns the rows and the totals of all matches."""
    rows = _within(entries, start, end)
    if meal_with:
        wanted = _meals([r for r in rows if _key(r.entry) == meal_with])
        rows = [r for r in rows if r.entry.get("meal_id") in wanted]
    if food_keys:
        rows = [r for r in rows if _key(r.entry) in food_keys]
    if color:
        rows = [r for r in rows if r.entry["color"] == color]
    if source:
        rows = [r for r in rows if r.entry["source"] == source]
    groups: dict[tuple[Any, ...], list[_Row]] = defaultdict(list)
    for row in rows:
        groups[tuple(_group_value(row, g) for g in group_by)].append(row)
    table = [(values, _aggregate(items)) for values, items in groups.items()]
    names = lambda item: tuple("" if v is None else str(v) for v in item[0])  # noqa: E731
    table.sort(key=names)  # equal values stay in group order
    if sort != "group":
        table.sort(key=lambda item: _sortable(item[1][sort]), reverse=True)
    columns = [c for m in METRICS if m in metrics for c in _COLUMNS[m]]
    result_rows = []
    for values, agg in table[:limit]:
        row: dict[str, Any] = dict(zip(group_by, values))
        if "meal" in group_by and row["meal"] is not None:
            row["meal_start"] = agg["first"].isoformat()
        row.update({c: agg[c] for c in columns})
        row["first"], row["last"] = agg["first"].isoformat(), agg["last"].isoformat()
        result_rows.append(row)
    total = _aggregate(rows)
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "rows": result_rows,
        "rows_total": len(table),
        "totals": {k: total[k] for k in ("count", "kcal_total", "water_ml_total", "days", "meals")},
    }


def food_report(
    entries: Sequence[Mapping[str, Any]], food_key: str, start: date, end: date
) -> dict[str, Any]:
    """Everything about one food in a date range, with the foods eaten in the same meals."""
    rows = _within(entries, start, end)
    mine = [r for r in rows if _key(r.entry) == food_key]
    own_meals = _meals(mine)
    seen: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        meal = row.entry.get("meal_id")
        if meal in own_meals and _key(row.entry) != food_key:
            seen[_key(row.entry)].add(meal)
    companions = sorted(seen.items(), key=lambda item: (-len(item[1]), item[0]))[:COMPANIONS]
    by_hour = [0] * 24
    by_weekday = dict.fromkeys(WEEKDAYS, 0)
    for row in mine:
        by_hour[dt_util.as_local(row.ts).hour] += 1
        by_weekday[WEEKDAYS[row.day.weekday()]] += 1
    agg = _aggregate(mine)
    newest = sorted(mine, key=lambda r: r.ts, reverse=True)[:LAST_ENTRIES]
    return {
        "food_key": food_key,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "count": agg["count"],
        "days": agg["days"],
        "meals": agg["meals"],
        "kcal_total": agg["kcal_total"],
        "kcal_avg": agg["kcal_avg"],
        "amount_total": _amount_sum(mine),
        "amount_avg": agg["amount_avg"],
        "by_hour": by_hour,
        "by_weekday": by_weekday,
        "last_entries": [
            {k: r.entry[k] for k in ("ts", "amount", "unit", "kcal")} for r in newest
        ],
        "companions": [
            {"food_key": key, "count": len(meals), "share": round(len(meals) / len(own_meals), 2)}
            for key, meals in companions
        ],
    }
