"""Takeout: the eating_out flag, the weekly count across the Monday 04:00 boundary and the log speech."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from homeassistant.core import HomeAssistant

from .conftest import FakeAI, call, local

pytestmark = pytest.mark.usefixtures("setup")

ID = "media-source://media_source/local/food_intake"
LAST = "That was your takeout for this week."


async def pizza(hass: HomeAssistant, when: Any, **extra: Any) -> dict[str, Any]:
    return await call(hass, "log", food="pizza", kcal=900, color="orange", eating_out=True, when=when.isoformat(), **extra)  # type: ignore[return-value]


async def used(hass: HomeAssistant, **data: Any) -> tuple[int, int]:
    status = await call(hass, "status", **data)
    return status["eating_out_used"], status["eating_out_left"]  # type: ignore[index]


def options(hass: HomeAssistant, setup: Any, **values: Any) -> None:
    hass.config_entries.async_update_entry(setup, options=values)


# --- the flag ----------------------------------------------------------------------------------------------------


async def test_the_log_service_sets_the_flag_and_the_default_is_false(hass: HomeAssistant, ai: FakeAI) -> None:
    out = await call(hass, "log", food="pizza", kcal=900, color="orange", eating_out=True)
    plain = await call(hass, "log", food="apple", kcal=80, color="green")
    assert out["entry"]["eating_out"] is True and plain["entry"]["eating_out"] is False  # type: ignore[index]
    assert ai.tasks == []


@pytest.mark.parametrize(
    ("answer", "given", "expected"),
    [({"eating_out": "yes"}, None, True), ({"eating_out": "no"}, None, False), ({}, None, False),
     ({"eating_out": "yes"}, False, False), ({"eating_out": "no"}, True, True)],
)
async def test_the_estimate_sets_the_flag_unless_the_caller_said_otherwise(
    hass: HomeAssistant, ai: FakeAI, answer: dict[str, str], given: bool | None, expected: bool
) -> None:
    ai.queue({"kcal": 900, "color": "orange", "confidence": "medium", **answer})
    extra = {} if given is None else {"eating_out": given}
    resp = await call(hass, "log", food="I ordered pizza", **extra)
    assert resp["entry"]["eating_out"] is expected  # type: ignore[index]
    task = ai.tasks[0]
    assert "eating_out" in FakeAI.fields(task) and "restaurant" in task.instructions and "takeout" in task.instructions


@pytest.fixture
def photos(media_dir: Path) -> Path:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "p.jpg").write_bytes(b"\xff\xd8jpeg")
    return folder


@pytest.mark.parametrize(("key", "expected"), [("pizza|out", True), ("pizza|a round pizza|out", True), ("pizza", False), ("pizza|a round pizza", False)])
async def test_a_photo_marks_takeout_at_the_end_of_the_food_key(hass: HomeAssistant, ai: FakeAI, photos: Path, key: str, expected: bool) -> None:
    ai.queue({"food": "pizza", "fraction_eaten": 1, "kcal_eaten": 900, "color": "orange", "confidence": "medium", "food_key": key})
    proposal = await call(hass, "log_photo", before=f"{ID}/p.jpg")
    assert "|out" in ai.tasks[0].instructions and "takeout" in ai.tasks[0].instructions
    resp = await call(hass, "confirm_pending")
    assert resp["entry"]["eating_out"] is expected and resp["entry"]["food_key"] == "pizza"  # type: ignore[index]
    assert proposal is not None


# --- the count --------------------------------------------------------------------------------------------------


async def test_status_counts_this_weeks_takeouts_against_the_option(hass: HomeAssistant, setup: Any) -> None:
    assert await used(hass) == (0, 1)
    await pizza(hass, local(2026, 11, 24, 19, 0))
    assert await used(hass) == (1, 0)
    options(hass, setup, eating_out_per_week=3)
    await hass.async_block_till_done()
    assert await used(hass) == (1, 2)
    await pizza(hass, local(2026, 11, 25, 19, 0))
    assert await used(hass) == (2, 1)


async def test_the_left_count_never_goes_below_zero_and_zero_means_none_allowed(hass: HomeAssistant, setup: Any) -> None:
    await pizza(hass, local(2026, 11, 24, 19, 0))
    await pizza(hass, local(2026, 11, 25, 19, 0))
    assert await used(hass) == (2, 0)
    options(hass, setup, eating_out_per_week=0)
    await hass.async_block_till_done()
    assert await used(hass) == (2, 0)


@pytest.mark.parametrize(
    ("entry_at", "now", "expected"),
    [
        ((2026, 11, 23, 3, 59), "2026-11-28 12:00", (0, 1)),   # Monday 03:59 is still the Sunday before
        ((2026, 11, 23, 4, 0), "2026-11-28 12:00", (1, 0)),    # Monday 04:00 starts the week
        ((2026, 11, 23, 4, 0), "2026-11-30 03:59", (1, 0)),    # Sunday night is still this week
        ((2026, 11, 23, 4, 0), "2026-11-30 04:00", (0, 1)),    # the next Monday 04:00 starts a new week
        ((2026, 11, 30, 3, 59), "2026-11-30 03:59", (1, 0)),   # Sunday's last minute counts for the week ending
        ((2026, 11, 30, 3, 59), "2026-11-30 04:00", (0, 1)),
        ((2026, 11, 30, 4, 0), "2026-11-30 04:00", (1, 0)),
    ],
)
async def test_the_week_runs_monday_04_00_to_monday_04_00(
    hass: HomeAssistant, freezer: Any, entry_at: tuple[int, ...], now: str, expected: tuple[int, int]
) -> None:
    freezer.move_to("2026-12-01 12:00:00+01:00")
    await pizza(hass, local(*entry_at))
    freezer.move_to(f"{now}:00+01:00")
    assert await used(hass) == expected


async def test_a_status_for_a_past_day_counts_the_week_of_that_day(hass: HomeAssistant) -> None:
    await pizza(hass, local(2026, 11, 18, 19, 0))
    assert await used(hass, date="2026-11-20") == (1, 0)
    assert await used(hass, date="2026-11-22") == (1, 0)  # the Sunday of that week
    assert await used(hass, date="2026-11-23") == (0, 1)
    assert await used(hass) == (0, 1)


async def test_the_entries_of_one_meal_count_once(hass: HomeAssistant) -> None:
    await pizza(hass, local(2026, 11, 24, 19, 0))
    await pizza(hass, local(2026, 11, 24, 19, 10))  # the cola of the same meal
    assert await used(hass) == (1, 0)
    await pizza(hass, local(2026, 11, 25, 12, 0))
    assert await used(hass) == (2, 0)


async def test_changing_or_deleting_the_entry_changes_the_count(hass: HomeAssistant) -> None:
    entry = (await pizza(hass, local(2026, 11, 24, 19, 0)))["entry"]
    assert await used(hass) == (1, 0)
    await call(hass, "delete_entry", entry_id=entry["id"])
    assert await used(hass) == (0, 1)


# --- the log speech ---------------------------------------------------------------------------------------------------


async def test_the_last_takeout_of_the_week_is_named_in_the_reply(hass: HomeAssistant) -> None:
    resp = await pizza(hass, local(2026, 11, 28, 12, 0))
    assert resp["speech"].endswith(LAST)
    assert resp["speech"].count(LAST) == 1


async def test_a_takeout_with_more_left_a_second_item_or_a_normal_entry_gets_no_line(hass: HomeAssistant, setup: Any) -> None:
    options(hass, setup, eating_out_per_week=2)
    await hass.async_block_till_done()
    assert LAST not in (await pizza(hass, local(2026, 11, 26, 19, 0)))["speech"]  # one is left
    last = await pizza(hass, local(2026, 11, 27, 19, 0))
    assert last["speech"].endswith(LAST)
    cola = await pizza(hass, local(2026, 11, 27, 19, 10))
    assert LAST not in cola["speech"]  # the same meal
    plain = await call(hass, "log", food="apple", kcal=80, color="green")
    assert LAST not in plain["speech"]


async def test_over_the_weekly_count_the_reply_stays_neutral(hass: HomeAssistant) -> None:
    await pizza(hass, local(2026, 11, 24, 19, 0))
    second = await pizza(hass, local(2026, 11, 25, 19, 0))
    assert LAST not in second["speech"] and "takeout" not in second["speech"].lower()


async def test_no_takeout_allowed_means_no_line(hass: HomeAssistant, setup: Any) -> None:
    options(hass, setup, eating_out_per_week=0)
    await hass.async_block_till_done()
    assert LAST not in (await pizza(hass, local(2026, 11, 28, 12, 0)))["speech"]


# --- the option -------------------------------------------------------------------------------------------------------
