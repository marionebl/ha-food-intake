"""Tests for reading active energy (Apple Health daily cumulative kcal)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.food_intake.active import async_active_energy, daily_active

ENTITY = "sensor.test_active_energy"
TZ = dt_util.get_time_zone("Europe/Berlin")


@pytest.fixture(autouse=True)
def _tz():
    dt_util.set_default_time_zone(TZ)
    yield
    dt_util.set_default_time_zone(dt_util.UTC)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=TZ)


def test_maximum_of_the_day_wins() -> None:
    states = [(at(28, 13, 27), "12"), (at(28, 15), "23"), (at(28, 18), "437"), (at(28, 19), "300")]
    assert daily_active(states) == {date(2026, 11, 28): 437.0}


def test_each_day_is_counted_on_its_own() -> None:
    states = [(at(27, 17, 55), "344"), (at(28, 13, 27), "12")]
    assert daily_active(states) == {date(2026, 11, 27): 344.0, date(2026, 11, 28): 12.0}


def test_stale_state_from_yesterday_does_not_count_for_today() -> None:
    # 344 stays the state after midnight until the first sync; its last_changed is still the 27th.
    active = daily_active([(at(27, 17, 55), "344")])
    assert active.get(date(2026, 11, 28), 0) == 0
    assert active[date(2026, 11, 27)] == 344.0


def test_the_local_date_of_last_changed_decides() -> None:
    utc = datetime(2026, 11, 27, 23, 30, tzinfo=dt_util.UTC)  # 00:30 on the 28th in Berlin
    assert daily_active([(utc, "5")]) == {date(2026, 11, 28): 5.0}


@pytest.mark.parametrize("bad", ["unavailable", "unknown", "", "abc", "nan", "inf"])
def test_non_numeric_states_are_ignored(bad: str) -> None:
    assert daily_active([(at(28, 10), "100"), (at(28, 11), bad)]) == {date(2026, 11, 28): 100.0}


def test_only_non_numeric_states_give_nothing() -> None:
    assert daily_active([(at(28, 10), "unavailable")]) == {}


@pytest.mark.usefixtures("recorder_mock")
async def test_reads_history_ignoring_gaps(hass: HomeAssistant, freezer) -> None:
    for when, state in (
        (at(27, 17, 55), "344"),
        (at(27, 18), "unavailable"),
        (at(28, 8), "12"),
        (at(28, 9), "unavailable"),
        (at(28, 13, 27), "437"),
    ):
        freezer.move_to(when)
        hass.states.async_set(ENTITY, state)
        await async_wait_recording_done(hass)
    freezer.move_to(at(28, 14))

    active = await async_active_energy(hass, ENTITY, at(28, 14))

    assert active == {date(2026, 11, 27): 344.0, date(2026, 11, 28): 437.0}


@pytest.mark.usefixtures("recorder_mock")
async def test_current_state_counts_even_if_not_recorded_yet(hass: HomeAssistant) -> None:
    now = dt_util.utcnow()
    hass.states.async_set(ENTITY, "250")

    active = await async_active_energy(hass, ENTITY, now)

    assert active[dt_util.as_local(now).date()] == 250.0


@pytest.mark.usefixtures("recorder_mock")
async def test_no_history_and_no_state_gives_empty_dict(hass: HomeAssistant) -> None:
    assert await async_active_energy(hass, ENTITY, dt_util.utcnow()) == {}


# Live data of 2026-11-29: HA restarted at 07:52:52 and republished yesterday's final value,
# so the new state has a last_changed of today. The phone synced 53 at 08:40.
LIVE = [(at(28, 21, 31), "458"), (at(28, 23, 24), "513"), (at(29, 7, 52), "513")]


def test_a_value_republished_at_the_start_of_the_day_is_not_todays_energy() -> None:
    assert daily_active(LIVE) == {date(2026, 11, 28): 513.0}


def test_the_first_real_value_of_the_day_replaces_the_republished_one() -> None:
    active = daily_active(LIVE + [(at(29, 8, 40), "53")])
    assert active == {date(2026, 11, 28): 513.0, date(2026, 11, 29): 53.0}


def test_later_values_of_the_day_still_use_the_maximum() -> None:
    active = daily_active(LIVE + [(at(29, 8, 40), "53"), (at(29, 12), "210"), (at(29, 13), "190")])
    assert active[date(2026, 11, 29)] == 210.0


def test_republished_values_are_skipped_in_any_order_of_input() -> None:
    assert daily_active(list(reversed(LIVE + [(at(29, 8, 40), "53")])))[date(2026, 11, 29)] == 53.0


def test_a_republished_value_after_a_day_without_data_is_skipped_too() -> None:
    assert daily_active([(at(27, 20), "344"), (at(29, 8), "344")]) == {date(2026, 11, 27): 344.0}


def test_the_same_value_later_in_the_day_still_counts() -> None:
    active = daily_active([(at(28, 20), "344"), (at(29, 8), "10"), (at(29, 9), "344")])
    assert active[date(2026, 11, 29)] == 344.0


@pytest.mark.usefixtures("recorder_mock")
async def test_exact_live_sequence_through_the_recorder(hass: HomeAssistant, freezer) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")

    async def put(when: datetime, state: str, restart: bool = False) -> None:
        freezer.move_to(when)
        if restart:  # a restart creates a new state object, so last_changed is "now"
            hass.states.async_remove(ENTITY)
        hass.states.async_set(ENTITY, state)
        await async_wait_recording_done(hass)

    await put(at(28, 21, 31), "458")
    await put(at(28, 23, 24), "513")
    await put(at(29, 7, 52), "513", restart=True)
    freezer.move_to(at(29, 8, 0))
    before = await async_active_energy(hass, ENTITY, at(29, 8, 0))
    assert before == {date(2026, 11, 28): 513.0}

    await put(at(29, 8, 40), "53")
    after = await async_active_energy(hass, ENTITY, at(29, 8, 41))
    assert after == {date(2026, 11, 28): 513.0, date(2026, 11, 29): 53.0}


@pytest.mark.usefixtures("recorder_mock")
async def test_no_start_of_window_snapshot_is_counted(hass: HomeAssistant, freezer) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(at(28, 12) - timedelta(days=60))
    hass.states.async_set(ENTITY, "999")
    await async_wait_recording_done(hass)
    freezer.move_to(at(28, 12))

    active = await async_active_energy(hass, ENTITY, at(28, 12))

    window_start = (at(28, 12) - timedelta(days=35)).date()
    assert window_start not in active
