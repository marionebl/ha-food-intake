"""Tests for the Health outbox: values that must reach Apple Health, fetched and marked by a Shortcut."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import probatio
import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.food_intake.const import HEALTH_GRACE_MINUTES
from custom_components.food_intake.storage import make_entry

from .conftest import call, local

pytestmark = pytest.mark.usefixtures("setup")

ITEM_KEYS = {"id", "kind", "value", "unit", "when"}


async def log(hass: HomeAssistant, food: str = "soup", kcal: int = 300, **extra: Any) -> dict[str, Any]:
    return (await call(hass, "log", food=food, kcal=kcal, color="green", **extra))["entry"]  # type: ignore[index]


_CLOCK: list[Any] = []


@pytest.fixture(autouse=True)
def _clock(freezer: Any) -> None:
    _CLOCK[:] = [freezer]


async def pending(hass: HomeAssistant, **data: Any) -> list[dict[str, Any]]:
    """The outbox after the grace period of entries logged now."""
    _CLOCK[0].tick(timedelta(minutes=HEALTH_GRACE_MINUTES))
    return (await call(hass, "health_pending", **data))["items"]  # type: ignore[index]


async def mark(hass: HomeAssistant, *ids: str) -> int:
    return (await call(hass, "health_mark_synced", ids=list(ids)))["marked"]  # type: ignore[index]


def stored(setup: Any, entry_id: str) -> dict[str, Any]:
    entry = setup.runtime_data.manager.store.get_entry(entry_id)
    assert entry is not None
    return entry


# --- the flag --------------------------------------------------------------------------------------------------------


async def test_a_new_entry_is_not_synced(hass: HomeAssistant) -> None:
    assert (await log(hass))["health_synced"] is False


def test_make_entry_starts_unsynced() -> None:
    assert make_entry(food="soup", kcal=300, color="green", source="manual")["health_synced"] is False


async def test_the_flag_is_persisted(hass: HomeAssistant, hass_storage: dict) -> None:
    entry = await log(hass)
    assert hass_storage["food_intake"]["data"]["entries"][0]["id"] == entry["id"]
    assert hass_storage["food_intake"]["data"]["entries"][0]["health_synced"] is False


# --- health_pending --------------------------------------------------------------------------------------------------


async def test_an_entry_with_only_kcal_gives_one_energy_item(hass: HomeAssistant) -> None:
    entry = await log(hass, kcal=300, when=local(2026, 11, 28, 9, 30).isoformat())

    assert await call(hass, "health_pending") == {
        "items": [
            {
                "id": f"{entry['id']}:energy",
                "kind": "dietary_energy",
                "value": 300,
                "unit": "kcal",
                "when": "2026-11-28T09:30:00+01:00",
            }
        ]
    }


async def test_an_entry_with_only_water_gives_one_water_item(hass: HomeAssistant) -> None:
    entry = await log(hass, food="water", kcal=0, water_ml=250)

    items = await pending(hass)

    assert items == [
        {"id": f"{entry['id']}:water", "kind": "water", "value": 250, "unit": "mL", "when": entry["ts"]}
    ]


async def test_an_entry_with_kcal_and_water_gives_two_items(hass: HomeAssistant) -> None:
    entry = await log(hass, food="latte", kcal=120, water_ml=200)

    items = await pending(hass)

    assert [(i["id"], i["kind"], i["value"], i["unit"]) for i in items] == [
        (f"{entry['id']}:energy", "dietary_energy", 120, "kcal"),
        (f"{entry['id']}:water", "water", 200, "mL"),
    ]
    assert all(set(i) == ITEM_KEYS and i["when"] == entry["ts"] for i in items)


async def test_when_is_local_iso_8601_with_an_offset(hass: HomeAssistant) -> None:
    await log(hass, when="2026-11-27T11:00:00+00:00")
    assert (await pending(hass))[0]["when"] == "2026-11-27T12:00:00+01:00"


async def test_an_entry_without_kcal_and_water_is_synced_at_once(hass: HomeAssistant, setup: Any) -> None:
    entry = await log(hass, food="black tea", kcal=0, water_ml=0)

    assert entry["health_synced"] is True
    assert stored(setup, entry["id"])["health_synced"] is True
    assert await pending(hass) == []


async def test_items_are_oldest_first(hass: HomeAssistant) -> None:
    late = await log(hass, "late", 100, when=local(2026, 11, 28, 11).isoformat())
    early = await log(hass, "early", 200, when=local(2026, 11, 28, 7).isoformat())
    middle = await log(hass, "middle", 300, when=local(2026, 11, 27, 20).isoformat())

    assert [i["id"] for i in await pending(hass)] == [
        f"{middle['id']}:energy",
        f"{early['id']}:energy",
        f"{late['id']}:energy",
    ]


async def test_only_the_last_30_tracker_days_are_sent(hass: HomeAssistant) -> None:
    await log(hass, "too old", 100, when=local(2026, 10, 30, 3, 59).isoformat())  # tracker day 30 days back
    first = await log(hass, "first day", 200, when=local(2026, 10, 30, 4, 0).isoformat())  # tracker day 29 days back

    assert [i["id"] for i in await pending(hass)] == [f"{first['id']}:energy"]


async def test_limit_defaults_to_100_and_keeps_the_oldest(hass: HomeAssistant, setup: Any) -> None:
    store = setup.runtime_data.manager.store
    ids = []
    for n in range(105):
        entry = make_entry(
            food=f"f{n}", kcal=10, color="green", source="manual", ts=local(2026, 11, 20, 8) + timedelta(minutes=n)
        )
        ids.append(entry["id"])
        await store.async_add_entry(entry)

    items = await pending(hass)
    assert [i["id"] for i in items] == [f"{i}:energy" for i in ids[:100]]
    assert [i["id"] for i in await pending(hass, limit=2)] == [f"{i}:energy" for i in ids[:2]]


async def test_limit_must_be_positive(hass: HomeAssistant) -> None:
    with pytest.raises(probatio.Invalid):
        await call(hass, "health_pending", limit=0)


async def test_pending_is_read_only_and_repeatable(hass: HomeAssistant) -> None:
    await log(hass)
    assert await pending(hass) == await pending(hass)
    assert len(await pending(hass)) == 1


# --- health_mark_synced ----------------------------------------------------------------------------------------------


async def test_marking_all_items_syncs_the_entry(hass: HomeAssistant, setup: Any) -> None:
    entry = await log(hass, food="latte", kcal=120, water_ml=200)

    assert await mark(hass, f"{entry['id']}:energy", f"{entry['id']}:water") == 2

    assert await pending(hass) == []
    assert stored(setup, entry["id"])["health_synced"] is True


async def test_an_entry_is_synced_only_when_energy_and_water_are_marked(hass: HomeAssistant, setup: Any) -> None:
    entry = await log(hass, food="latte", kcal=120, water_ml=200)

    assert await mark(hass, f"{entry['id']}:energy") == 1
    assert stored(setup, entry["id"])["health_synced"] is False
    assert [i["id"] for i in await pending(hass)] == [f"{entry['id']}:water"]

    assert await mark(hass, f"{entry['id']}:water") == 1
    assert stored(setup, entry["id"])["health_synced"] is True
    assert await pending(hass) == []


async def test_marking_persists(hass: HomeAssistant, hass_storage: dict) -> None:
    entry = await log(hass)
    await mark(hass, f"{entry['id']}:energy")
    assert hass_storage["food_intake"]["data"]["entries"][0]["health_synced"] is True


async def test_unknown_ids_are_ignored(hass: HomeAssistant) -> None:
    entry = await log(hass, kcal=300)

    assert await mark(hass, "nope", "nope:energy", f"{entry['id']}:other", f"{entry['id']}:water", "weight:nope", "") == 0
    assert [i["id"] for i in await pending(hass)] == [f"{entry['id']}:energy"]
    assert await mark(hass) == 0


async def test_unknown_ids_do_not_stop_known_ones(hass: HomeAssistant) -> None:
    entry = await log(hass)
    assert await mark(hass, "nope", f"{entry['id']}:energy") == 1
    assert await pending(hass) == []


async def test_ids_are_required(hass: HomeAssistant) -> None:
    with pytest.raises(probatio.Invalid):
        await call(hass, "health_mark_synced")
    with pytest.raises(probatio.Invalid):
        await call(hass, "health_mark_synced", ids="abc")


# --- deletes and edits -----------------------------------------------------------------------------------------------


async def test_a_deleted_entry_never_appears(hass: HomeAssistant) -> None:
    entry = await log(hass, food="latte", kcal=120, water_ml=200)
    keep = await log(hass, food="apple", kcal=50)
    await call(hass, "delete_entry", entry_id=entry["id"])

    assert [i["id"] for i in await pending(hass)] == [f"{keep['id']}:energy"]
    assert await mark(hass, f"{entry['id']}:energy") == 0


async def test_an_edit_before_the_sync_changes_the_value(hass: HomeAssistant) -> None:
    entry = await log(hass, kcal=300)
    await call(hass, "update_entry", entry_id=entry["id"], kcal=450)

    assert [(i["id"], i["value"]) for i in await pending(hass)] == [(f"{entry['id']}:energy", 450)]


async def test_an_edit_of_the_health_values_after_the_sync_is_refused(hass: HomeAssistant, setup: Any) -> None:
    entry = await log(hass, kcal=300)
    await mark(hass, f"{entry['id']}:energy")

    with pytest.raises(ServiceValidationError, match="already in Apple Health"):
        await call(hass, "update_entry", entry_id=entry["id"], kcal=450, water_ml=100)

    assert stored(setup, entry["id"])["kcal"] == 300 and stored(setup, entry["id"])["health_synced"] is True
    assert await pending(hass) == []


# --- entries from before the outbox ----------------------------------------------------------------------------------


async def test_stored_entries_without_the_key_count_as_synced(hass: HomeAssistant, hass_storage: dict, setup: Any) -> None:
    old = make_entry(food="old", kcal=500, color="yellow", source="manual", water_ml=200, ts=local(2026, 11, 27, 12))
    del old["health_synced"]
    hass_storage["food_intake"] = {"version": 1, "key": "food_intake", "data": {"entries": [old]}}
    store = setup.runtime_data.manager.store

    await store.async_load()

    assert store.get_entry(old["id"])["health_synced"] is True
    assert await pending(hass) == []
    assert await mark(hass, f"{old['id']}:energy") == 1  # still a known item


async def test_old_entries_do_not_hide_new_ones(hass: HomeAssistant, hass_storage: dict, setup: Any) -> None:
    old = make_entry(food="old", kcal=500, color="yellow", source="manual", ts=local(2026, 11, 27, 12))
    del old["health_synced"]
    hass_storage["food_intake"] = {"version": 1, "key": "food_intake", "data": {"entries": [old]}}
    await setup.runtime_data.manager.store.async_load()

    new = await log(hass, "new", 100)

    assert [i["id"] for i in await pending(hass)] == [f"{new['id']}:energy"]


# --- weights ---------------------------------------------------------------------------------------------------------


async def test_a_weight_is_a_pending_item_and_can_be_marked(hass: HomeAssistant) -> None:
    weight = (await call(hass, "log_weight", kg=85.4, when=local(2026, 11, 28, 7, 15).isoformat()))["weight"]  # type: ignore[index]

    assert await pending(hass) == [
        {"id": f"weight:{weight['id']}", "kind": "weight", "value": 85.4, "unit": "kg", "when": "2026-11-28T07:15:00+01:00"}
    ]
    assert await mark(hass, f"weight:{weight['id']}") == 1
    assert await pending(hass) == []


async def test_weights_and_entries_are_mixed_oldest_first(hass: HomeAssistant) -> None:
    entry = await log(hass, "soup", 300, when=local(2026, 11, 28, 8).isoformat())
    weight = (await call(hass, "log_weight", kg=85.4, when=local(2026, 11, 28, 7).isoformat()))["weight"]  # type: ignore[index]
    water = await log(hass, "water", 0, water_ml=250, when=local(2026, 11, 28, 9).isoformat())

    assert [i["id"] for i in await pending(hass)] == [
        f"weight:{weight['id']}",
        f"{entry['id']}:energy",
        f"{water['id']}:water",
    ]


async def test_weights_older_than_30_tracker_days_are_not_sent(hass: HomeAssistant) -> None:
    await call(hass, "log_weight", kg=90, when=local(2026, 10, 30, 3, 59).isoformat())
    assert await pending(hass) == []
