"""Tests for reading active energy (Apple Health daily cumulative kcal)."""

from __future__ import annotations

from datetime import date, datetime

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
