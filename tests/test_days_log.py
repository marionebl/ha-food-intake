"""Tests for the daily log: rollover snapshots, corrections, backfill, daily_summary and export_csv."""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from .conftest import call, local

pytestmark = pytest.mark.usefixtures("setup")

DAY_FIELDS = [
    "date", "eaten", "green", "yellow", "orange", "entries_count", "budget", "base_budget",
    "activity_bonus", "active_energy", "range_low", "range_high", "range_position", "tdee",
    "tdee_source", "trend_weight", "weight", "logged", "fast",
]
ENTRY_FIELDS = [
    "id", "ts", "date", "time", "food", "amount", "unit", "kcal", "cum_kcal_day", "color", "source", "confidence",
    "code", "source_db", "recipe_id", "note",
]
BUDGET_FIELDS = [
    "budget", "base_budget", "activity_bonus", "active_energy", "range_low", "range_high",
    "range_position", "tdee", "tdee_source",
]


async def rollover(hass: HomeAssistant, freezer, when: str = "2026-11-29 04:00:06") -> None:
    freezer.move_to(f"{when}+01:00")
    year, month, day = (int(p) for p in when[:10].split("-"))
    async_fire_time_changed(hass, local(year, month, day, 4, 0, 6))
    await hass.async_block_till_done()


async def summary(hass: HomeAssistant, start: str, end: str) -> dict[str, dict[str, Any]]:
    resp = await call(hass, "daily_summary", start=start, end=end)
    return {row["date"]: row for row in resp["days"]}


async def _log(hass: HomeAssistant, food: str, kcal: int, color: str = "yellow", **extra) -> dict:
    return (await call(hass, "log", food=food, kcal=kcal, color=color, **extra))["entry"]


async def _day_28(hass: HomeAssistant) -> None:
    await _log(hass, "salad", 400, "green", when="2026-11-28T08:00:00")
    await _log(hass, "fries", 600, "orange", when="2026-11-28T12:30:00")


async def test_rollover_stores_a_row_for_the_day_that_ended(hass: HomeAssistant, freezer) -> None:
    await _day_28(hass)
    await rollover(hass, freezer)

    row = (await summary(hass, "2026-11-28", "2026-11-28"))["2026-11-28"]

    assert row == {
        "date": "2026-11-28", "eaten": 1000, "green": 400, "yellow": 0, "orange": 600,
        "entries_count": 2, "budget": 1900, "base_budget": 1900, "activity_bonus": 0,
        "active_energy": 0, "range_low": 1650, "range_high": 2000, "range_position": "below",
        "tdee": None, "tdee_source": "start", "trend_weight": None, "weight": None,
        "logged": True, "fast": False, "final": True,
    }


async def test_rollover_row_has_activity_weight_and_trend(hass: HomeAssistant, freezer, weights: list, active: dict) -> None:
    weights.append((local(2026, 11, 28, 7), 80.0))
    weights.append((local(2026, 11, 28, 21), 79.5))
    active[date(2026, 11, 28)] = 300
    await _day_28(hass)
    await rollover(hass, freezer)

    row = (await summary(hass, "2026-11-28", "2026-11-28"))["2026-11-28"]

    assert (row["activity_bonus"], row["active_energy"], row["budget"]) == (150, 300, 2050)
    assert row["weight"] == 79.5
    assert row["trend_weight"] == 79.5  # the last reading of the day starts the trend


async def test_row_of_a_marked_and_a_fasting_day(hass: HomeAssistant, setup, freezer) -> None:
    await call(hass, "set_day_logged", date="2026-11-28", logged=False)
    hass.config_entries.async_update_entry(setup, options={"fast_weekdays": ["sat"]})
    await hass.async_block_till_done()
    await rollover(hass, freezer)
    row = (await summary(hass, "2026-11-28", "2026-11-28"))["2026-11-28"]
    assert (row["logged"], row["fast"], row["range_position"]) == (False, True, "fasting")


async def test_budget_in_the_row_stays_after_a_later_budget_change(hass: HomeAssistant, setup, freezer, hass_storage) -> None:
    await _day_28(hass)
    await rollover(hass, freezer)

    hass.config_entries.async_update_entry(setup, options={"start_budget": 1700})
    await hass.async_block_till_done()

    days = await summary(hass, "2026-11-28", "2026-11-29")
    assert (days["2026-11-28"]["budget"], days["2026-11-28"]["range_low"]) == (1900, 1650)
    assert days["2026-11-29"]["budget"] == 1700


async def test_corrections_update_totals_but_not_the_budget(hass: HomeAssistant, freezer) -> None:
    salad = await _log(hass, "salad", 400, "green", when="2026-11-28T08:00:00")
    fries = await _log(hass, "fries", 600, "orange", when="2026-11-28T12:30:00")
    await rollover(hass, freezer)

    async def row() -> dict[str, Any]:
        return (await summary(hass, "2026-11-28", "2026-11-28"))["2026-11-28"]

    before = await row()

    await call(hass, "update_entry", entry_id=salad["id"], kcal=250)
    after = await row()
    assert (after["eaten"], after["green"], after["entries_count"]) == (850, 250, 2)

    await call(hass, "delete_entry", entry_id=fries["id"])
    after = await row()
    assert (after["eaten"], after["orange"], after["entries_count"]) == (250, 0, 1)

    await _log(hass, "late tea", 100, "yellow", when="2026-11-28T20:00:00")
    after = await row()
    assert (after["eaten"], after["yellow"], after["entries_count"]) == (350, 100, 2)

    await call(hass, "set_day_logged", date="2026-11-28", logged=False)
    after = await row()
    assert after["logged"] is False

    for field in BUDGET_FIELDS:
        assert after[field] == before[field], field


async def test_moving_an_entry_to_another_day_updates_both_rows(hass: HomeAssistant, setup, freezer) -> None:
    await _log(hass, "a", 300, "green", when="2026-11-27T12:00:00")
    moved = await _log(hass, "b", 200, "green", when="2026-11-28T12:00:00")
    await rollover(hass, freezer)
    await setup.runtime_data.manager.async_backfill()  # the 27th has no snapshot
    days = await summary(hass, "2026-11-27", "2026-11-28")
    assert (days["2026-11-27"]["eaten"], days["2026-11-28"]["eaten"]) == (300, 200)

    await call(hass, "update_entry", entry_id=moved["id"], when="2026-11-27T13:00:00")
    days = await summary(hass, "2026-11-27", "2026-11-28")
    assert (days["2026-11-27"]["eaten"], days["2026-11-28"]["eaten"]) == (500, 0)


async def test_backfill_creates_rows_from_entries_without_budget(hass: HomeAssistant, setup, weights: list) -> None:
    weights.append((local(2026, 11, 22, 7), 79.5))
    await _log(hass, "a", 1200, "yellow", when="2026-11-20T12:00:00")
    await _log(hass, "b", 800, "green", when="2026-11-22T12:00:00")
    await _log(hass, "c", 300, "orange", when="2026-11-22T13:00:00")

    await setup.runtime_data.manager.async_backfill()
    days = await summary(hass, "2026-11-19", "2026-11-28")

    assert sorted(d for d in days) == [f"2026-11-{n}" for n in range(20, 29)]  # first entry day to today
    first = days["2026-11-20"]
    assert (first["eaten"], first["yellow"], first["entries_count"], first["logged"], first["fast"]) == (1200, 1200, 1, True, False)
    assert first["final"] is True
    for field in BUDGET_FIELDS:
        assert first[field] is None, field
    assert days["2026-11-21"]["eaten"] == 0 and days["2026-11-21"]["entries_count"] == 0
    assert (days["2026-11-22"]["eaten"], days["2026-11-22"]["green"], days["2026-11-22"]["orange"]) == (1100, 800, 300)
    assert days["2026-11-22"]["weight"] == 79.5
    assert days["2026-11-28"]["final"] is False  # today is live, not backfilled


async def test_backfill_keeps_existing_snapshots_and_is_repeatable(hass: HomeAssistant, setup, freezer) -> None:
    await _day_28(hass)
    await rollover(hass, freezer)
    await _log(hass, "x", 100, "green", when="2026-11-26T12:00:00")
    manager = setup.runtime_data.manager

    await manager.async_backfill()
    await manager.async_backfill()
    days = await summary(hass, "2026-11-26", "2026-11-28")

    assert days["2026-11-28"]["budget"] == 1900
    assert days["2026-11-26"]["budget"] is None
    assert len(days) == 3


async def test_startup_backfills_the_days_missed_while_home_assistant_was_down(
    hass: HomeAssistant, setup, freezer, hass_storage
) -> None:
    await _day_28(hass)
    freezer.move_to("2026-12-01 10:00:00+01:00")  # no rollover ran for the 28th, 29th and 30th
    await hass.config_entries.async_reload(setup.entry_id)
    await hass.async_block_till_done()

    days = await summary(hass, "2026-11-28", "2026-12-01")

    assert sorted(days) == ["2026-11-28", "2026-11-29", "2026-11-30", "2026-12-01"]
    assert (days["2026-11-28"]["eaten"], days["2026-11-28"]["budget"], days["2026-11-28"]["final"]) == (1000, None, True)
    assert days["2026-11-30"]["eaten"] == 0
    assert days["2026-12-01"]["final"] is False


async def test_without_entries_nothing_is_backfilled(hass: HomeAssistant, setup) -> None:
    await setup.runtime_data.manager.async_backfill()
    assert list(await summary(hass, "2026-11-01", "2026-11-28")) == ["2026-11-28"]


async def test_daily_summary_includes_today_as_a_live_row(hass: HomeAssistant) -> None:
    await _log(hass, "soup", 300, "green")
    days = await summary(hass, "2026-11-28", "2026-11-28")
    row = days["2026-11-28"]
    assert row["final"] is False
    assert (row["eaten"], row["green"], row["entries_count"], row["budget"]) == (300, 300, 1, 1900)
    assert set(row) == set(DAY_FIELDS) | {"final"}


async def test_daily_summary_is_sorted_and_defaults_to_the_last_30_days(hass: HomeAssistant, setup) -> None:
    await _log(hass, "old", 100, "green", when="2026-10-20T12:00:00")  # before the default window
    await _log(hass, "recent", 100, "green", when="2026-11-10T12:00:00")
    await setup.runtime_data.manager.async_backfill()

    resp = await call(hass, "daily_summary")
    dates = [row["date"] for row in resp["days"]]

    assert dates == sorted(dates)
    assert dates[0] == "2026-10-30" and dates[-1] == "2026-11-28"
    assert len(dates) == 30


async def test_daily_summary_end_before_start_is_an_error(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError):
        await call(hass, "daily_summary", start="2026-11-28", end="2026-11-01")


async def test_daily_summary_only_supports_responses(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("food_intake", "daily_summary", {}, blocking=True)


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


async def test_export_csv_writes_both_files(hass: HomeAssistant, freezer, media_dir: Path, weights: list) -> None:
    weights.append((local(2026, 11, 28, 7), 79.5))
    await _day_28(hass)
    await rollover(hass, freezer)

    resp = await call(hass, "export_csv", start="2026-11-28", end="2026-11-28")

    base = "media-source://media_source/local/food_intake/export/"
    assert resp == {
        "daily": base + "daily_20261128-20261128.csv",
        "entries": base + "entries_20261128-20261128.csv",
        "rows": 1,
    }
    folder = media_dir / "food_intake" / "export"
    header, rows = read_csv(folder / "daily_20261128-20261128.csv")
    assert header == DAY_FIELDS
    assert rows == [{
        "date": "2026-11-28", "eaten": "1000", "green": "400", "yellow": "0", "orange": "600",
        "entries_count": "2", "budget": "1900", "base_budget": "1900", "activity_bonus": "0",
        "active_energy": "0", "range_low": "1650", "range_high": "2000", "range_position": "below",
        "tdee": "", "tdee_source": "start", "trend_weight": "79.5", "weight": "79.5",
        "logged": "true", "fast": "false",
    }]
    header, rows = read_csv(folder / "entries_20261128-20261128.csv")
    assert header == ENTRY_FIELDS
    assert [(r["date"], r["time"], r["food"], r["kcal"], r["color"]) for r in rows] == [
        ("2026-11-28", "08:00:00", "salad", "400", "green"),
        ("2026-11-28", "12:30:00", "fries", "600", "orange"),
    ]
    assert rows[0]["amount"] == "1.0" and rows[0]["unit"] == "portion" and rows[0]["source"] == "manual"
    assert rows[0]["confidence"] == rows[0]["code"] == rows[0]["source_db"] == rows[0]["recipe_id"] == rows[0]["note"] == ""


async def test_export_csv_defaults_to_all_data_and_skips_today(hass: HomeAssistant, setup, media_dir: Path) -> None:
    await _log(hass, "a", 500, "green", when="2026-11-20T12:00:00")
    await _log(hass, "b", 500, "green", when="2026-11-26T12:00:00")
    await _log(hass, "today", 500, "green")
    await setup.runtime_data.manager.async_backfill()

    resp = await call(hass, "export_csv")

    assert resp["rows"] == 8  # the 20th to the 27th: today is not final yet
    assert resp["daily"].endswith("daily_20261120-20261127.csv")
    assert resp["entries"].endswith("entries_20261120-20261127.csv")
    _, rows = read_csv(media_dir / "food_intake" / "export" / "daily_20261120-20261127.csv")
    assert rows[0]["date"] == "2026-11-20" and rows[-1]["date"] == "2026-11-27"
    assert rows[0]["budget"] == ""
    _, entries = read_csv(media_dir / "food_intake" / "export" / "entries_20261120-20261127.csv")
    assert [e["food"] for e in entries] == ["a", "b"]


async def test_export_csv_range_limits_rows_and_entries(hass: HomeAssistant, setup, media_dir: Path) -> None:
    await _log(hass, "a", 500, "green", when="2026-11-20T12:00:00")
    await _log(hass, "b", 500, "green", when="2026-11-24T12:00:00")
    await setup.runtime_data.manager.async_backfill()

    resp = await call(hass, "export_csv", start="2026-11-23", end="2026-11-25")

    assert resp["rows"] == 3
    _, entries = read_csv(media_dir / "food_intake" / "export" / "entries_20261123-20261125.csv")
    assert [e["food"] for e in entries] == ["b"]


async def test_export_csv_keeps_unicode_and_quotes_commas(hass: HomeAssistant, setup, media_dir: Path) -> None:
    await _log(hass, "Müsli, mit Obst", 300, "green", when="2026-11-27T08:00:00", note='he said "ok"')
    await setup.runtime_data.manager.async_backfill()
    await call(hass, "export_csv", start="2026-11-27", end="2026-11-27")
    _, entries = read_csv(media_dir / "food_intake" / "export" / "entries_20261127-20261127.csv")
    assert entries[0]["food"] == "Müsli, mit Obst" and entries[0]["note"] == 'he said "ok"'


async def test_export_csv_overwrites_a_file_of_the_same_range(hass: HomeAssistant, setup, media_dir: Path) -> None:
    await _log(hass, "a", 500, "green", when="2026-11-27T12:00:00")
    await setup.runtime_data.manager.async_backfill()
    await call(hass, "export_csv", start="2026-11-27", end="2026-11-27")
    await _log(hass, "b", 100, "green", when="2026-11-27T13:00:00")
    await call(hass, "export_csv", start="2026-11-27", end="2026-11-27")
    _, rows = read_csv(media_dir / "food_intake" / "export" / "daily_20261127-20261127.csv")
    assert [r["eaten"] for r in rows] == ["600"]


async def test_export_csv_without_a_media_directory_is_an_error(hass: HomeAssistant) -> None:
    hass.config.media_dirs = {}
    with pytest.raises(ServiceValidationError):
        await call(hass, "export_csv")


def test_entry_rows_are_a_minute_series_with_a_running_day_total() -> None:
    from custom_components.food_intake.daily_log import entry_rows

    def entry(eid: str, ts: str, kcal: int) -> dict[str, Any]:
        return {"id": eid, "ts": ts, "food": eid, "kcal": kcal, "color": "green"}

    rows = entry_rows([
        entry("c", "2026-11-29T09:27:41+01:00", 95),
        entry("a", "2026-11-28T21:10:05+01:00", 300),
        entry("b", "2026-11-29T02:30:59+01:00", 120),
    ])
    assert [r["id"] for r in rows] == ["a", "b", "c"]
    assert [r["ts"] for r in rows] == ["2026-11-28T21:10", "2026-11-29T02:30", "2026-11-29T09:27"]
    assert [r["date"] for r in rows] == ["2026-11-28", "2026-11-28", "2026-11-29"]
    assert [r["cum_kcal_day"] for r in rows] == [300, 420, 95]
