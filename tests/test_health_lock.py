"""Entries that are already in Apple Health keep their Health values; the outbox waits a grace period."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.food_intake.storage import make_entry

from .conftest import call, local

pytestmark = pytest.mark.usefixtures("setup")

IN_HEALTH = "That entry is already in Apple Health, so I can't"


async def log(hass: HomeAssistant, food: str = "soup", kcal: int = 550, **extra: Any) -> dict[str, Any]:
    return (await call(hass, "log", food=food, kcal=kcal, color="green", **extra))["entry"]  # type: ignore[index]


def stored(setup: Any, entry_id: str) -> dict[str, Any]:
    entry = setup.runtime_data.manager.store.get_entry(entry_id)
    assert entry is not None
    return entry


async def synced(hass: HomeAssistant, setup: Any, **extra: Any) -> dict[str, Any]:
    entry = await log(hass, "A bowl of spaghetti bolognese", 550, **extra)
    stored(setup, entry["id"])["health_synced"] = True
    return entry


# --- update_entry ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "word"),
    [
        ({"kcal": 600}, "kilocalories"),
        ({"water_ml": 100}, "water"),
        ({"amount": 2}, "amount"),
        ({"when": "2026-11-28T09:00:00"}, "time"),
    ],
)
async def test_a_health_value_of_a_synced_entry_cannot_change(hass: HomeAssistant, setup: Any, change: dict, word: str) -> None:
    entry = await synced(hass, setup)
    with pytest.raises(ServiceValidationError) as err:
        await call(hass, "update_entry", entry_id=entry["id"], **change)
    assert str(err.value) == f"{IN_HEALTH} change its {word}. Log a correction instead."
    assert stored(setup, entry["id"])["kcal"] == 550 and stored(setup, entry["id"])["ts"] == entry["ts"]


async def test_the_same_value_is_not_a_change(hass: HomeAssistant, setup: Any) -> None:
    entry = await synced(hass, setup)
    status = await call(hass, "update_entry", entry_id=entry["id"], kcal=550, amount=entry["amount"], water_ml=0, when=entry["ts"], note="x")
    assert status["entries"][0]["note"] == "x"  # type: ignore[index]


async def test_two_health_values_are_named_together_and_nothing_is_applied(hass: HomeAssistant, setup: Any) -> None:
    entry = await synced(hass, setup)
    with pytest.raises(ServiceValidationError) as err:
        await call(hass, "update_entry", entry_id=entry["id"], kcal=600, water_ml=100, note="x", food="stew")
    assert "kilocalories and water" in str(err.value)
    assert (stored(setup, entry["id"])["note"], stored(setup, entry["id"])["food"]) == (entry["note"], entry["food"])


async def test_an_entry_that_is_only_partly_in_health_is_locked(hass: HomeAssistant, setup: Any) -> None:
    entry = await log(hass, "latte", 120, water_ml=200)
    await call(hass, "health_mark_synced", ids=[f"{entry['id']}:energy"])
    assert stored(setup, entry["id"])["health_synced"] is False and stored(setup, entry["id"]).get("health_marked")
    with pytest.raises(ServiceValidationError, match="already in Apple Health"):
        await call(hass, "update_entry", entry_id=entry["id"], water_ml=250)


async def test_name_colour_note_and_recipe_of_a_synced_entry_can_change(hass: HomeAssistant, setup: Any) -> None:
    entry = await synced(hass, setup)
    status = await call(hass, "update_entry", entry_id=entry["id"], food="Spaghetti Bolognese", color="yellow", note="n", recipe_id="r1")
    updated = status["entries"][0]  # type: ignore[index]
    assert (updated["food"], updated["color"], updated["note"], updated["recipe_id"]) == ("Spaghetti Bolognese", "yellow", "n", "r1")
    assert (updated["kcal"], updated["health_synced"], updated["locked"]) == (550, True, True)


async def test_an_entry_with_nothing_in_health_is_not_locked(hass: HomeAssistant, setup: Any) -> None:
    entry = await log(hass, "black tea", 0, water_ml=0)  # synced at once: there is nothing to send
    assert stored(setup, entry["id"])["health_synced"] is True and entry["locked"] is False
    status = await call(hass, "update_entry", entry_id=entry["id"], kcal=5)
    assert status["entries"][0]["kcal"] == 5  # type: ignore[index]


async def test_an_unsynced_entry_can_change_everything(hass: HomeAssistant) -> None:
    entry = await log(hass)
    status = await call(hass, "update_entry", entry_id=entry["id"], kcal=600, water_ml=100, amount=2)
    assert status["entries"][0]["kcal"] == 600  # type: ignore[index]


# --- delete_entry ------------------------------------------------------------------------------------------------


async def test_a_synced_entry_cannot_be_deleted(hass: HomeAssistant, setup: Any) -> None:
    entry = await synced(hass, setup)
    with pytest.raises(ServiceValidationError) as err:
        await call(hass, "delete_entry", entry_id=entry["id"])
    assert str(err.value) == f"{IN_HEALTH} delete it."
    assert setup.runtime_data.manager.store.get_entry(entry["id"]) is not None


async def test_a_partly_synced_entry_cannot_be_deleted_but_an_unsynced_one_can(hass: HomeAssistant, setup: Any) -> None:
    part = await log(hass, "latte", 120, water_ml=200)
    await call(hass, "health_mark_synced", ids=[f"{part['id']}:water"])
    with pytest.raises(ServiceValidationError, match="already in Apple Health"):
        await call(hass, "delete_entry", entry_id=part["id"])
    fresh = await log(hass, "apple", 50)
    assert (await call(hass, "delete_entry", entry_id=fresh["id"]))["entries"][0]["id"] == part["id"]  # type: ignore[index]


# --- the flag in responses ---------------------------------------------------------------------------------------


async def test_status_and_list_entries_say_which_entries_are_locked(hass: HomeAssistant, setup: Any) -> None:
    locked = await synced(hass, setup)
    open_ = await log(hass, "apple", 50)
    assert (locked["locked"], open_["locked"]) == (False, False)  # the log reply is from before the sync
    for entries in ((await call(hass, "status"))["entries"], (await call(hass, "list_entries"))["entries"]):  # type: ignore[index]
        assert {e["id"]: e["locked"] for e in entries} == {locked["id"]: True, open_["id"]: False}
    assert "locked" not in stored(setup, locked["id"])


# --- the grace period --------------------------------------------------------------------------------------------


async def test_an_entry_waits_ten_minutes_before_it_is_pending(hass: HomeAssistant, freezer: Any) -> None:
    entry = await log(hass)
    assert (await call(hass, "health_pending"))["items"] == []  # type: ignore[index]
    freezer.tick(timedelta(minutes=9, seconds=59))
    assert (await call(hass, "health_pending"))["items"] == []  # type: ignore[index]
    freezer.tick(timedelta(seconds=1))
    assert [i["id"] for i in (await call(hass, "health_pending"))["items"]] == [f"{entry['id']}:energy"]  # type: ignore[index]


async def test_a_quick_correction_still_works_inside_the_grace_period(hass: HomeAssistant) -> None:
    entry = await log(hass)
    status = await call(hass, "update_entry", entry_id=entry["id"], kcal=450)
    assert status["entries"][0]["kcal"] == 450  # type: ignore[index]


async def test_weights_have_no_grace_period(hass: HomeAssistant) -> None:
    weight = (await call(hass, "log_weight", kg=85.4))["weight"]  # type: ignore[index]
    assert [i["id"] for i in (await call(hass, "health_pending"))["items"]] == [f"weight:{weight['id']}"]  # type: ignore[index]


async def test_the_grace_period_counts_from_the_entry_time(hass: HomeAssistant, setup: Any) -> None:
    old = make_entry(food="old", kcal=100, color="green", source="manual", ts=local(2026, 11, 28, 11, 0))
    await setup.runtime_data.manager.store.async_add_entry(old)
    assert [i["id"] for i in (await call(hass, "health_pending"))["items"]] == [f"{old['id']}:energy"]  # type: ignore[index]
