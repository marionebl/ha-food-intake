"""Tests for the persistent store."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import uuid

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.food_intake.storage import FoodIntakeStore, make_entry


def test_make_entry_fills_defaults() -> None:
    entry = make_entry(food="soup", kcal=300, color="green", source="manual")
    uuid.UUID(entry["id"])
    assert datetime.fromisoformat(entry["ts"]).tzinfo is not None
    assert entry["amount"] == 1.0
    assert entry["unit"] == "portion"
    assert entry["recipe_id"] is None
    assert entry["confidence"] is None
    assert entry["note"] is None
    assert entry["photos"] == []


def test_make_entry_keeps_given_values() -> None:
    ts = datetime(2026, 11, 28, 12, 0, tzinfo=dt_util.UTC)
    entry = make_entry(
        food="soup", amount=2, unit="bowl", kcal=300, color="yellow", source="voice",
        ts=ts, recipe_id="r1", confidence="high", note="n", photos=["a.jpg"],
    )
    assert entry["amount"] == 2.0
    assert entry["unit"] == "bowl"
    assert dt_util.parse_datetime(entry["ts"]) == ts
    assert (entry["recipe_id"], entry["confidence"], entry["note"], entry["photos"]) == ("r1", "high", "n", ["a.jpg"])


async def test_entries_are_saved_and_reloaded(hass: HomeAssistant, hass_storage: dict) -> None:
    store = FoodIntakeStore(hass)
    await store.async_load()
    entry = make_entry(food="soup", kcal=300, color="green", source="manual")
    await store.async_add_entry(entry)

    saved = hass_storage["food_intake"]
    assert saved["version"] == 1
    assert saved["data"]["entries"] == [entry]

    again = FoodIntakeStore(hass)
    await again.async_load()
    assert again.entries == [entry]


async def test_empty_store_loads(hass: HomeAssistant, hass_storage: dict) -> None:
    store = FoodIntakeStore(hass)
    await store.async_load()
    assert store.entries == []
    assert store.tdee is None
    assert store.get_recipe("x") is None


async def test_get_update_delete(hass: HomeAssistant, hass_storage: dict) -> None:
    store = FoodIntakeStore(hass)
    await store.async_load()
    entry = make_entry(food="soup", kcal=300, color="green", source="manual")
    await store.async_add_entry(entry)

    assert store.get_entry(entry["id"]) == entry
    updated = await store.async_update_entry(entry["id"], {"kcal": 350, "note": "x"})
    assert updated["kcal"] == 350 and updated["food"] == "soup"
    assert hass_storage["food_intake"]["data"]["entries"][0]["kcal"] == 350

    assert await store.async_delete_entry(entry["id"]) is True
    assert store.get_entry(entry["id"]) is None
    assert hass_storage["food_intake"]["data"]["entries"] == []
    assert await store.async_delete_entry(entry["id"]) is False


async def test_unknown_entry_update_returns_none(hass: HomeAssistant, hass_storage: dict) -> None:
    store = FoodIntakeStore(hass)
    await store.async_load()
    assert await store.async_update_entry("nope", {"kcal": 1}) is None


async def test_entries_between_is_start_inclusive_end_exclusive_and_sorted(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    store = FoodIntakeStore(hass)
    await store.async_load()
    base = datetime(2026, 11, 28, 12, 0, tzinfo=dt_util.UTC)
    for food, offset in (("late", 2), ("early", 0), ("after", 5)):
        await store.async_add_entry(
            make_entry(food=food, kcal=1, color="green", source="manual", ts=base + timedelta(hours=offset))
        )
    found = store.entries_between(base, base + timedelta(hours=5))
    assert [e["food"] for e in found] == ["early", "late"]


async def test_recipe_cache_and_tdee_persist(hass: HomeAssistant, hass_storage: dict) -> None:
    store = FoodIntakeStore(hass)
    await store.async_load()
    await store.async_set_recipe("r1", title="Dal", kcal_per_serving=450, color="green")
    await store.async_set_tdee({"tdee": 2300.5, "date": "2026-11-28", "source": "adaptive", "days_used": 20})

    again = FoodIntakeStore(hass)
    await again.async_load()
    recipe = again.get_recipe("r1")
    assert recipe["title"] == "Dal" and recipe["kcal_per_serving"] == 450 and recipe["color"] == "green"
    datetime.fromisoformat(recipe["estimated_at"])
    assert again.tdee["tdee"] == 2300.5


async def test_excluded_days_are_saved_and_reloaded(hass: HomeAssistant, hass_storage: dict) -> None:
    store = FoodIntakeStore(hass)
    await store.async_load()
    assert store.excluded_days == set()

    await store.async_set_day_logged(date(2026, 11, 28), False)
    await store.async_set_day_logged(date(2026, 11, 20), False)
    assert hass_storage["food_intake"]["data"]["excluded_days"] == ["2026-11-20", "2026-11-28"]

    again = FoodIntakeStore(hass)
    await again.async_load()
    assert again.is_logged(date(2026, 11, 28)) is False
    assert again.is_logged(date(2026, 11, 27)) is True

    await again.async_set_day_logged(date(2026, 11, 28), True)
    await again.async_set_day_logged(date(2026, 11, 28), True)
    assert again.excluded_days == {date(2026, 11, 20)}
