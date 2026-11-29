"""Tests for the query and food_report services and their pure functions."""

from __future__ import annotations

from datetime import date
import time
from typing import Any

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.food_intake import meals, query
from custom_components.food_intake.storage import make_entry

from .conftest import call, local

pytestmark = pytest.mark.usefixtures("setup")

START, END = date(2026, 11, 1), date(2026, 11, 30)


def make(
    day: int, hour: int, minute: int, key: str, kcal: int, color: str = "yellow", source: str = "manual",
    unit: str = "portion", water: int = 0, vessel: str | None = None, amount: float = 1,
) -> dict[str, Any]:
    return make_entry(
        food=key.title(), kcal=kcal, color=color, source=source, unit=unit, water_ml=water,
        vessel_id=vessel, amount=amount, food_key=key, ts=local(2026, 11, day, hour, minute),
    )


def with_meals(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Assign meal ids per tracker day (all test entries are after 04:00)."""
    for day in {e["ts"][:10] for e in items}:
        todays = [e for e in items if e["ts"][:10] == day]
        assigned = meals.assign(todays)
        for entry in todays:
            entry["meal_id"] = assigned[entry["id"]]
    return items


@pytest.fixture
def data() -> list[dict[str, Any]]:
    return with_meals([
        make(23, 8, 0, "oats", 300, unit="bowl"),                       # Monday
        make(23, 8, 20, "banana", 100, "green"),
        make(23, 8, 30, "water", 0, "green", unit="glass", water=250, vessel="v1"),
        make(23, 19, 0, "pasta", 600, source="photo", unit="plate", vessel="v2"),
        make(23, 19, 20, "wine", 120, "orange", unit="glass"),
        make(24, 8, 10, "oats", 320, unit="bowl"),                      # Tuesday
        make(24, 19, 30, "pasta", 700, source="photo", unit="plate", vessel="v2"),
        make(24, 20, 30, "salad", 80, "green"),
        make(25, 13, 0, "pasta", 650, unit="plate"),                    # Wednesday
        make(25, 13, 10, "salad", 70, "green"),
        make(25, 13, 12, "water", 0, "green", unit="glass", water=300, vessel="v1"),
    ])


def rows(data: list[dict[str, Any]], **kw: Any) -> list[dict[str, Any]]:
    return query.run(data, start=START, end=END, **kw)["rows"]


def by(rows_: list[dict[str, Any]], field: str, key: str = "count") -> dict[Any, Any]:
    return {r[field]: r[key] for r in rows_}


def test_the_default_groups_by_food_with_all_the_columns(data: list[dict[str, Any]]) -> None:
    result = query.run(data, start=START, end=END)
    pasta = result["rows"][0]
    assert result["rows"][0]["food"] == "pasta"
    assert pasta == {
        "food": "pasta", "count": 3, "kcal_total": 1950, "kcal_avg": 650, "water_ml_total": 0,
        "amount_avg": 1, "days": 3, "first": data[3]["ts"], "last": data[8]["ts"],
    }
    assert by(result["rows"], "food") == {"pasta": 3, "oats": 2, "salad": 2, "water": 2, "banana": 1, "wine": 1}
    assert result["totals"] == {"count": 11, "kcal_total": 2940, "water_ml_total": 550, "days": 3, "meals": 6}
    assert (result["start"], result["end"]) == ("2026-11-01", "2026-11-30")


def test_group_by_day_weekday_hour(data: list[dict[str, Any]]) -> None:
    assert by(rows(data, group_by=["day"], sort="group"), "day") == {"2026-11-23": 5, "2026-11-24": 3, "2026-11-25": 3}
    assert by(rows(data, group_by=["weekday"]), "weekday") == {"mon": 5, "tue": 3, "wed": 3}
    assert by(rows(data, group_by=["hour"]), "hour") == {8: 4, 19: 3, 20: 1, 13: 3}


def test_group_by_color_source_container_vessel(data: list[dict[str, Any]]) -> None:
    assert by(rows(data, group_by=["color"]), "color") == {"yellow": 5, "green": 5, "orange": 1}
    assert by(rows(data, group_by=["source"]), "source") == {"manual": 9, "photo": 2}
    assert by(rows(data, group_by=["container"]), "container") == {"glass": 3, "plate": 3, "bowl": 2, None: 3}
    assert by(rows(data, group_by=["vessel"]), "vessel") == {None: 7, "v1": 2, "v2": 2}


def test_group_by_meal_has_the_drinks_without_a_meal(data: list[dict[str, Any]]) -> None:
    result = rows(data, group_by=["meal"])
    assert len(result) == 7 and by(result, "meal")[None] == 2
    breakfast = next(r for r in result if r["meal"] == data[0]["meal_id"])
    assert (breakfast["count"], breakfast["kcal_total"], breakfast["meal_start"]) == (2, 400, data[0]["ts"])
    assert all("meal_start" in r for r in result if r["meal"])


def test_two_group_by_fields(data: list[dict[str, Any]]) -> None:
    result = rows(data, group_by=["food", "weekday"], sort="group")
    assert {(r["food"], r["weekday"]): r["count"] for r in result}[("pasta", "tue")] == 1
    assert len(result) == 11 and all({"food", "weekday"} <= set(r) for r in result)


def test_filters(data: list[dict[str, Any]]) -> None:
    assert by(rows(data, food_keys=["pasta", "salad"]), "food") == {"pasta": 3, "salad": 2}
    assert by(rows(data, color="green"), "food") == {"water": 2, "salad": 2, "banana": 1}
    assert by(rows(data, source="photo"), "food") == {"pasta": 2}
    narrow = query.run(data, start=date(2026, 11, 24), end=date(2026, 11, 24))
    assert narrow["totals"]["count"] == 3


def test_meal_with_keeps_the_entries_of_meals_with_that_food(data: list[dict[str, Any]]) -> None:
    assert by(rows(data, meal_with="wine"), "food") == {"pasta": 1, "wine": 1}
    assert by(rows(data, meal_with="wine", food_keys=["pasta"]), "food") == {"pasta": 1}
    assert by(rows(data, meal_with="salad", group_by=["day"]), "day") == {"2026-11-24": 1, "2026-11-25": 2}
    assert rows(data, meal_with="water") == []  # drinks have no meal


def test_metrics_choose_the_columns(data: list[dict[str, Any]]) -> None:
    result = rows(data, metrics=["meals", "days"], group_by=["food"], food_keys=["pasta"])
    assert result == [{"food": "pasta", "days": 3, "meals": 3, "first": data[3]["ts"], "last": data[8]["ts"]}]
    result = rows(data, metrics=["water_ml", "amount"], food_keys=["water"])
    assert result[0]["water_ml_total"] == 550 and "kcal_total" not in result[0] and result[0]["amount_avg"] == 1


def test_sort_and_limit(data: list[dict[str, Any]]) -> None:
    assert [r["food"] for r in rows(data, sort="kcal_total", limit=2)] == ["pasta", "oats"]
    assert [r["food"] for r in rows(data, sort="group")][:2] == ["banana", "oats"]
    assert [r["food"] for r in rows(data, sort="last", limit=1)] == ["water"]
    result = query.run(data, start=START, end=END, limit=1)
    assert len(result["rows"]) == 1 and result["rows_total"] == 6 and result["totals"]["count"] == 11


def test_empty_results(data: list[dict[str, Any]]) -> None:
    empty = {"count": 0, "kcal_total": 0, "water_ml_total": 0, "days": 0, "meals": 0}
    for items, kw in ((data, {"food_keys": ["nothing"]}), ([], {}), (data, {"color": "orange", "source": "photo"})):
        result = query.run(items, start=START, end=END, **kw)
        assert result["rows"] == [] and result["totals"] == empty and result["rows_total"] == 0
    assert query.run(data, start=date(2026, 12, 1), end=date(2026, 12, 2))["rows"] == []


def test_drinks_without_a_meal_are_still_countable_by_food(data: list[dict[str, Any]]) -> None:
    assert all(e["meal_id"] is None for e in data if e["food_key"] == "water")
    assert by(rows(data, food_keys=["water"]), "food") == {"water": 2}
    assert rows(data, food_keys=["water"], metrics=["meals"])[0]["meals"] == 0


def test_the_food_report(data: list[dict[str, Any]]) -> None:
    report = query.food_report(data, "pasta", START, END)
    assert (report["food_key"], report["count"], report["days"], report["meals"]) == ("pasta", 3, 3, 3)
    assert (report["kcal_total"], report["kcal_avg"], report["amount_total"], report["amount_avg"]) == (1950, 650, 3, 1)
    assert report["by_hour"][19] == 2 and report["by_hour"][13] == 1 and sum(report["by_hour"]) == 3
    assert len(report["by_hour"]) == 24
    assert report["by_weekday"] == {"mon": 1, "tue": 1, "wed": 1, "thu": 0, "fri": 0, "sat": 0, "sun": 0}
    assert [e["kcal"] for e in report["last_entries"]] == [650, 700, 600]  # newest first
    assert set(report["last_entries"][0]) == {"ts", "amount", "unit", "kcal"}
    assert report["companions"] == [
        {"food_key": "salad", "count": 1, "share": 0.33},
        {"food_key": "wine", "count": 1, "share": 0.33},
    ]


def test_the_report_keeps_the_last_10_and_the_top_10_companions() -> None:
    items = []
    for day in range(1, 13):
        items.append(make(day, 12, 0, "soup", 100))
        items.append(make(day, 12, 10, f"side{day:02d}", 10))
    items.append(make(13, 12, 0, "side01", 10))  # eaten alone
    report = query.food_report(with_meals(items), "soup", START, END)
    assert len(report["last_entries"]) == 10 and report["count"] == 12
    assert len(report["companions"]) == 10 and all(c["count"] == 1 for c in report["companions"])


def test_a_report_for_nothing_is_empty(data: list[dict[str, Any]]) -> None:
    report = query.food_report(data, "nothing", START, END)
    assert (report["count"], report["days"], report["kcal_avg"], report["companions"], report["last_entries"]) == (0, 0, 0, [], [])
    assert report["by_hour"] == [0] * 24 and sum(report["by_weekday"].values()) == 0


def test_500_entries_are_fast() -> None:
    items = [
        make(1 + n % 28, 6 + n % 14, (n * 7) % 60, f"food{n % 40}", 50 + n % 300, vessel=f"v{n % 5}")
        for n in range(500)
    ]
    items = with_meals(items)
    started = time.perf_counter()
    query.run(items, start=START, end=END, group_by=["food", "weekday"], metrics=["count", "kcal", "water_ml", "amount", "days", "meals"], meal_with="food3")
    query.run(items, start=START, end=END, group_by=["meal"])
    query.food_report(items, "food7", START, END)
    assert time.perf_counter() - started < 0.2


# --- the services -----------------------------------------------------------------------------------------------


async def seed(hass: HomeAssistant) -> None:
    for hour, minute, food, kcal in ((8, 0, "rice", 300), (8, 20, "banana", 100), (19, 0, "pasta", 600)):
        await call(hass, "log", food=food, kcal=kcal, color="yellow", when=local(2026, 11, 27, hour, minute).isoformat())
    await call(hass, "log", food="pasta", kcal=500, color="yellow", when=local(2026, 9, 1, 19, 0).isoformat())


async def test_the_query_service_defaults_to_the_last_30_days_and_foods(hass: HomeAssistant) -> None:
    await seed(hass)
    result = await call(hass, "query")
    assert {r["food"]: r["count"] for r in result["rows"]} == {"rice": 1, "banana": 1, "pasta": 1}
    assert (result["start"], result["end"]) == ("2026-10-30", "2026-11-28")
    wide = await call(hass, "query", start="2026-01-01", group_by=["food"], food_key="pasta")
    assert wide["rows"][0]["count"] == 2


async def test_the_query_service_takes_a_list_of_keys_and_two_groups(hass: HomeAssistant) -> None:
    await seed(hass)
    result = await call(hass, "query", food_key=["rice", "banana"], group_by=["food", "hour"], sort="group", limit=5)
    assert [(r["food"], r["hour"]) for r in result["rows"]] == [("banana", 8), ("rice", 8)]
    meal = await call(hass, "query", meal_with="rice", metrics=["count", "meals"])
    assert {r["food"] for r in meal["rows"]} == {"rice", "banana"}


async def test_the_query_service_is_validated(hass: HomeAssistant) -> None:
    for data in (
        {"group_by": []}, {"group_by": ["food", "day", "hour"]}, {"group_by": ["colour"]},
        {"metrics": ["sum"]}, {"sort": "random"}, {"limit": 0}, {"color": "blue"},
    ):
        with pytest.raises(Exception):
            await call(hass, "query", **data)
    with pytest.raises(ServiceValidationError):
        await call(hass, "query", start="2026-11-20", end="2026-11-10")


async def test_the_food_report_service(hass: HomeAssistant) -> None:
    await seed(hass)
    report = await call(hass, "food_report", food_key="pasta")
    assert (report["count"], report["days"]) == (1, 1) and report["last_entries"][0]["kcal"] == 600
    wide = await call(hass, "food_report", food_key="pasta", start="2026-01-01", end="2026-11-28")
    assert wide["count"] == 2
    with pytest.raises(ServiceValidationError):
        await call(hass, "food_report", food_key="pasta", start="2026-11-20", end="2026-11-10")


def test_amount_avg_is_per_unit_when_units_differ(data: list[dict[str, Any]]) -> None:
    mixed = with_meals([*data, make(26, 9, 0, "water", 0, "green", unit="ml", water=350, amount=350)])
    (water,) = rows(mixed, food_keys=["water"])
    assert water["amount_avg"] == {"glass": 1, "ml": 350}
    (pasta,) = rows(mixed, food_keys=["pasta"])
    assert pasta["amount_avg"] == 1  # one unit stays a number
    assert by(rows(mixed, group_by=["weekday"], food_keys=["water"]), "weekday", "amount_avg")["mon"] == 1
