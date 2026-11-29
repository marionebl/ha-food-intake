"""Tests for food identity (food_key, the catalog) and meals (meal_id)."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from custom_components.food_intake import context, foodkeys, meals
from custom_components.food_intake.storage import make_entry

from .conftest import FakeAI, call, local
from .test_context import store_of

pytestmark = pytest.mark.usefixtures("setup")

DAY = (2026, 11, 28)


@pytest.fixture
def photos(setup: object, media_dir: Path) -> Path:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "before.jpg").write_bytes(b"\xff\xd8jpeg")
    return folder


def at(hour: int, minute: int = 0) -> str:
    return local(*DAY, hour, minute).isoformat()


async def log(hass: HomeAssistant, food: str, hour: int, minute: int = 0, **kw: Any) -> dict[str, Any]:
    data: dict[str, Any] = {"food": food, "kcal": 100, "color": "yellow", "when": at(hour, minute)}
    data.update(kw)
    return (await call(hass, "log", **data))["entry"]  # type: ignore[index]


def estimate(key: str | None, kcal: int = 120) -> dict[str, Any]:
    data: dict[str, Any] = {"kcal": kcal, "color": "yellow", "confidence": "high"}
    if key is not None:
        data["food_key"] = key
    return data


# --- the normaliser and the matching ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("Diced apple", "apple"),
        ("Glass of plain water", "water"),
        ("Sliced fresh Apples!", "apple"),
        ("Tomatoes", "tomato"),
        ("lentils with a bit of rice", "lentil bit rice"),
        ("Hummus", "hummus"),
        ("Berries", "berry"),
        ("Tagliatelle with meat tomato sauce", "tagliatelle meat tomato sauce"),
        ("Milky coffee or latte in a ceramic cup", "milky coffee latte"),
        ("a", "a"),
    ],
)
def test_the_normaliser_gives_the_base_food(name: str, key: str) -> None:
    assert foodkeys.base_key(name) == key


def test_matching_goes_key_alias_normalised_then_new() -> None:
    catalog = {"latte": {"aliases": ["milky coffee"]}, "apple": {"aliases": []}, "tagliatelle bolognese": {"aliases": []}}
    assert foodkeys.match_key("latte", catalog) == "latte"
    assert foodkeys.match_key("milky coffee", catalog) == "latte"
    assert foodkeys.match_key("Milky  Coffee", catalog) == "latte"  # a normalised alias
    assert foodkeys.match_key("Diced Apples", catalog) == "apple"
    assert foodkeys.match_key("fresh latte", catalog) == "latte"
    assert foodkeys.match_key("Pear", catalog) == "pear"  # new, as the AI gave it
    assert foodkeys.match_key("tagliatelle  bolognese", catalog) == "tagliatelle bolognese"


def test_an_exact_key_beats_an_alias() -> None:
    catalog = {"coffee": {"aliases": []}, "latte": {"aliases": ["coffee"]}}
    assert foodkeys.match_key("coffee", catalog) == "coffee"


# --- the key on an entry ---------------------------------------------------------------------------


async def test_the_ai_key_is_stored_and_the_display_name_stays(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue(estimate("latte"))
    entry = (await call(hass, "log", food="Milky coffee or latte in a ceramic cup"))["entry"]
    assert (entry["food"], entry["food_key"]) == ("Milky coffee or latte in a ceramic cup", "latte")
    assert len(ai.tasks) == 1 and "food_key" in ai.fields(ai.tasks[0])


async def test_a_second_spelling_from_the_ai_joins_the_key(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue(estimate("latte"), estimate("Lattes"), estimate("tagliatelle bolognese"))
    await call(hass, "log", food="latte in a cup")
    assert (await call(hass, "log", food="big latte"))["entry"]["food_key"] == "latte"
    assert (await call(hass, "log", food="Tagliatelle with meat tomato sauce"))["entry"]["food_key"] == "tagliatelle bolognese"
    assert set(store_of(hass.config_entries.async_entries("food_intake")[0]).foods) == {"latte", "tagliatelle bolognese"}


async def test_the_prompt_lists_the_known_keys(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue(estimate("latte"), estimate("latte"))
    await call(hass, "log", food="latte")
    assert "Known food keys" not in ai.tasks[0].instructions
    await call(hass, "log", food="coffee with milk")
    assert "Known food keys (reuse one when it fits): latte" in ai.tasks[1].instructions


async def test_a_missing_ai_key_falls_back_to_the_normaliser(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue(estimate(None))
    assert (await call(hass, "log", food="Diced apple"))["entry"]["food_key"] == "apple"


async def test_a_manual_entry_without_the_ai_gets_a_key_and_joins_the_catalog(hass: HomeAssistant, ai: FakeAI) -> None:
    assert (await log(hass, "Diced apple", 8))["food_key"] == "apple"
    assert (await log(hass, "Apples", 9))["food_key"] == "apple"
    assert ai.tasks == []


def test_the_frequent_foods_group_by_key() -> None:
    now = datetime(2026, 11, 28, 12, 0, tzinfo=dt_util.get_default_time_zone())
    entries = [
        make_entry(food=n, kcal=50, color="green", source="manual", ts=now - timedelta(days=d), food_key="apple")
        for d, n in enumerate(("Diced apple", "Apple slices", "apple"), start=1)
    ]
    (food,) = context.frequent_foods(entries, now)
    assert (food["count"], food["food"]) == (3, "Diced apple")


@pytest.mark.usefixtures("photos")
async def test_a_photo_proposal_piggybacks_the_key_and_a_food_fix_rekeys(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({
        "food": "Tagliatelle with meat tomato sauce", "kcal_total_plate": 700, "fraction_eaten": 1.0,
        "kcal_eaten": 700, "color": "yellow", "confidence": "high", "food_key": "tagliatelle bolognese",
    })
    pending = (await call(hass, "log_photo", before="media-source://media_source/local/food_intake/before.jpg"))["pending"]
    assert pending["food_key"] == "tagliatelle bolognese" and len(ai.tasks) == 1
    entry = (await call(hass, "confirm_pending", food="Diced pear", kcal=80))["entry"]
    assert entry["food_key"] == "pear"


async def test_a_food_edit_updates_the_key(hass: HomeAssistant) -> None:
    entry = await log(hass, "Diced apple", 8)
    await call(hass, "update_entry", entry_id=entry["id"], food="Sliced pears")
    assert store_of(hass.config_entries.async_entries("food_intake")[0]).get_entry(entry["id"])["food_key"] == "pear"


# --- merging and renaming ---------------------------------------------------------------------------------


async def test_merge_foods_rewrites_entries_and_moves_aliases(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue(estimate("caffe latte"), estimate("latte"))
    await call(hass, "log", food="caffe latte")
    await call(hass, "log", food="latte macchiato")
    result = await call(hass, "merge_foods", source_key="caffe latte", target_key="latte")
    assert result == {"key": "latte", "entries": 1}
    setup = hass.config_entries.async_entries("food_intake")[0]
    assert {e["food_key"] for e in store_of(setup).entries} == {"latte"}
    assert list(store_of(setup).foods) == ["latte"] and "caffe latte" in store_of(setup).foods["latte"]["aliases"]
    ai.queue(estimate("caffe latte"))  # the AI keeps using the old key: the alias maps it
    assert (await call(hass, "log", food="another"))["entry"]["food_key"] == "latte"


async def test_merge_foods_is_validated(hass: HomeAssistant) -> None:
    await log(hass, "apple", 8)
    for source, target in (("apple", "apple"), ("nothing", "apple")):
        with pytest.raises(ServiceValidationError):
            await call(hass, "merge_foods", source_key=source, target_key=target)


async def test_rename_food_rewrites_entries_and_keeps_the_old_key_as_an_alias(hass: HomeAssistant, ai: FakeAI) -> None:
    await log(hass, "apple", 8)
    await log(hass, "apple", 9)
    assert await call(hass, "rename_food", key="apple", new_key=" Green  Apple ") == {"key": "green apple", "entries": 2}
    setup = hass.config_entries.async_entries("food_intake")[0]
    assert {e["food_key"] for e in store_of(setup).entries} == {"green apple"}
    assert store_of(setup).foods["green apple"]["aliases"] == ["apple"]
    assert (await log(hass, "apple", 10))["food_key"] == "green apple"
    await log(hass, "pear", 11)
    with pytest.raises(ServiceValidationError):
        await call(hass, "rename_food", key="pear", new_key="green apple")
    with pytest.raises(ServiceValidationError):
        await call(hass, "rename_food", key="nothing", new_key="x")
    with pytest.raises(ServiceValidationError):
        await call(hass, "rename_food", key="pear", new_key="  ")


# --- the startup backfill ------------------------------------------------------------------------------------


async def test_the_backfill_keys_old_entries_without_the_ai(hass: HomeAssistant, ai: FakeAI, setup: Any) -> None:
    names = ["Diced apple", "Glass of plain water", "Milky coffee or latte in a ceramic cup", "Tagliatelle with meat tomato sauce"]
    for hour, name in enumerate(names, start=7):
        await log(hass, name, hour)
    store = store_of(setup)
    for entry in store.entries:
        entry.pop("food_key")
        entry.pop("meal_id")
    store.foods.clear()
    await setup.runtime_data.manager.async_backfill()
    assert [e["food_key"] for e in store.entries] == [
        "apple", "water", "milky coffee latte", "tagliatelle meat tomato sauce",
    ]
    assert all("meal_id" in e for e in store.entries) and ai.tasks == []
    assert set(store.foods) == {"apple", "water", "milky coffee latte", "tagliatelle meat tomato sauce"}


# --- meals ------------------------------------------------------------------------------------------------------


async def meal_ids(setup: Any) -> list[str | None]:
    return [e["meal_id"] for e in store_of(setup).entries]


async def test_entries_less_than_45_minutes_apart_share_a_meal(hass: HomeAssistant, setup: Any) -> None:
    for hour, minute in ((12, 0), (12, 44), (13, 28), (14, 13)):
        await log(hass, "x", hour, minute)
    first, second, third, fourth = await meal_ids(setup)
    assert first == second == third  # the chain goes on while each gap is under 45 minutes
    assert fourth != first and fourth is not None  # 45 minutes exactly starts a new meal


async def test_the_gap_is_to_the_previous_entry_not_the_meal_start(hass: HomeAssistant, setup: Any) -> None:
    await log(hass, "x", 12, 0)
    await log(hass, "y", 12, 40)
    await log(hass, "z", 13, 20)
    assert len(set(await meal_ids(setup))) == 1


async def test_drinks_neither_start_nor_join_meals(hass: HomeAssistant, setup: Any) -> None:
    await log(hass, "bread", 12, 0)
    await log(hass, "water", 12, 10, kcal=0, water_ml=250, color="green")
    await log(hass, "cheese", 12, 40)
    await log(hass, "water", 15, 0, kcal=0, water_ml=250, color="green")
    bread, water, cheese, late = await meal_ids(setup)
    assert bread == cheese and water is None and late is None
    await log(hass, "latte", 12, 50, kcal=120, water_ml=200)  # a latte has kcal, so it is part of the meal
    assert (await meal_ids(setup))[3] == bread


async def test_a_new_tracker_day_starts_a_new_meal(hass: HomeAssistant, setup: Any) -> None:
    await call(hass, "log", food="late", kcal=100, color="yellow", when=local(2026, 11, 28, 3, 50).isoformat())
    await call(hass, "log", food="early", kcal=100, color="yellow", when=local(2026, 11, 28, 4, 10).isoformat())
    first, second = await meal_ids(setup)
    assert first != second


async def test_meals_are_recomputed_on_a_time_edit_and_a_delete(hass: HomeAssistant, setup: Any) -> None:
    a = await log(hass, "a", 12, 0)
    b = await log(hass, "b", 12, 30)
    c = await log(hass, "c", 13, 0)
    assert len(set(await meal_ids(setup))) == 1
    await call(hass, "update_entry", entry_id=b["id"], when=at(18, 0))
    ids = {e["id"]: e["meal_id"] for e in store_of(setup).entries}
    assert ids[a["id"]] != ids[c["id"]] != ids[b["id"]]  # c is 60 minutes from a, b is alone
    await call(hass, "update_entry", entry_id=b["id"], when=at(12, 30))
    assert len(set(await meal_ids(setup))) == 1
    await call(hass, "delete_entry", entry_id=b["id"])
    assert len(set(await meal_ids(setup))) == 2
    await call(hass, "update_entry", entry_id=a["id"], kcal=0, water_ml=250)  # now a drink
    assert (await meal_ids(setup))[0] is None


def test_assign_is_a_pure_function_of_one_day() -> None:
    base = local(*DAY, 12, 0)
    items = [
        make_entry(food=n, kcal=k, color="green", source="manual", ts=base + timedelta(minutes=m), water_ml=w)
        for n, k, m, w in (("a", 100, 0, 0), ("w", 0, 5, 250), ("b", 100, 30, 0), ("c", 100, 200, 0))
    ]
    result = meals.assign(items)
    assert result[items[1]["id"]] is None
    assert result[items[0]["id"]] == result[items[2]["id"]] != result[items[3]["id"]]
    assert meals.assign([]) == {}


async def test_the_backfill_assigns_meals_to_old_entries(hass: HomeAssistant, setup: Any) -> None:
    await log(hass, "a", 12, 0)
    await log(hass, "b", 12, 20)
    for entry in store_of(setup).entries:
        entry.pop("meal_id")
    await setup.runtime_data.manager.async_backfill()
    first, second = await meal_ids(setup)
    assert first == second and first is not None
