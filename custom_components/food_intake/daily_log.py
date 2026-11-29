"""Rows of the daily log and their CSV export. Pure functions."""

from __future__ import annotations

import csv
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from homeassistant.util import dt as dt_util

from .days import day_of

DAY_FIELDS = (
    "date", "eaten", "green", "yellow", "orange", "entries_count", "budget", "base_budget",
    "activity_bonus", "active_energy", "range_low", "range_high", "range_position", "tdee",
    "tdee_source", "trend_weight", "weight", "logged", "fast",
)
# Values that depend on the budget in effect that day; null without a snapshot.
BUDGET_FIELDS = (
    "budget", "base_budget", "activity_bonus", "active_energy", "range_low", "range_high",
    "range_position", "tdee", "tdee_source",
)
ENTRY_FIELDS = (
    "id", "ts", "date", "time", "food", "amount", "unit", "kcal", "cum_kcal_day", "color", "source",
    "confidence",
    "code", "source_db", "recipe_id", "note",
)


def totals(entries: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Intake, colours and entry count of one day's entries."""
    colors = {"green": 0, "yellow": 0, "orange": 0}
    for entry in entries:
        colors[entry["color"]] += entry["kcal"]
    return {"eaten": sum(colors.values()), **colors, "entries_count": len(entries)}


def row_from_status(status: Mapping[str, Any]) -> dict[str, Any]:
    """A log row from a day status."""
    return {
        "date": status["date"],
        **totals(status["entries"]),
        **{field: status[field] for field in BUDGET_FIELDS if field in status},
        "trend_weight": status["trend_weight"],
        "weight": status["weight"],
        "logged": status["day_logged"],
        "fast": status["fast_day"],
    }


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _write(path: Path, fields: Iterable[str], rows: Iterable[Mapping[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(fields)
        for row in rows:
            writer.writerow([_cell(row.get(field)) for field in fields])


def entry_row(entry: Mapping[str, Any]) -> dict[str, Any]:
    """An entry as an export row."""
    stamp = dt_util.as_local(dt_util.parse_datetime(entry["ts"]))  # type: ignore[arg-type]
    return {
        **entry,
        "ts": stamp.strftime("%Y-%m-%dT%H:%M"),
        "date": day_of(stamp).isoformat(),
        "time": stamp.strftime("%H:%M:%S"),
        "code": entry.get("barcode"),
    }


def entry_rows(entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Entries as export rows in time order, with the running total of their tracker day."""
    rows = sorted((entry_row(e) for e in entries), key=lambda r: (r["ts"], r["time"]))
    day, total = None, 0
    for row in rows:
        total = (total if row["date"] == day else 0) + row["kcal"]
        day, row["cum_kcal_day"] = row["date"], total
    return rows


def write_csv(
    folder: str,
    span: str,
    rows: Sequence[Mapping[str, Any]],
    entries: Sequence[Mapping[str, Any]],
) -> tuple[str, str]:
    """Write daily_<span>.csv and entries_<span>.csv; returns their file names."""
    target = Path(folder)
    target.mkdir(parents=True, exist_ok=True)
    daily, entries_name = f"daily_{span}.csv", f"entries_{span}.csv"
    _write(target / daily, DAY_FIELDS, rows)
    _write(target / entries_name, ENTRY_FIELDS, entry_rows(entries))
    return daily, entries_name
