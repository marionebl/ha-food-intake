"""Tests for reading weight history from the recorder."""

from __future__ import annotations

from datetime import timedelta

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.food_intake.weights import async_weight_readings

ENTITY = "sensor.test_weight"


@pytest.mark.usefixtures("recorder_mock")
async def test_reads_numeric_states_and_the_value_carried_into_the_window(hass: HomeAssistant, freezer) -> None:
    now = dt_util.utcnow()
    for days_ago, state in ((40, "85.0"), (20, "81.5"), (10, "unavailable"), (5, "80.2"), (1, "unknown")):
        freezer.move_to(now - timedelta(days=days_ago))
        hass.states.async_set(ENTITY, state)
        await async_wait_recording_done(hass)
    freezer.move_to(now)

    readings = await async_weight_readings(hass, ENTITY, now)

    # 85.0 was the last value before the window; unavailable/unknown are skipped.
    assert [value for _, value in readings] == [85.0, 81.5, 80.2]
    assert all(ts.tzinfo is not None for ts, _ in readings)
    assert readings == sorted(readings)
    assert readings[0][0] >= now - timedelta(days=35)


@pytest.mark.usefixtures("recorder_mock")
async def test_state_before_the_window_counts_as_start_value(hass: HomeAssistant, freezer) -> None:
    now = dt_util.utcnow()
    freezer.move_to(now - timedelta(days=60))
    hass.states.async_set(ENTITY, "83.0")
    await async_wait_recording_done(hass)
    freezer.move_to(now)

    readings = await async_weight_readings(hass, ENTITY, now)

    assert [value for _, value in readings] == [83.0]


@pytest.mark.usefixtures("recorder_mock")
async def test_no_history_gives_empty_list(hass: HomeAssistant) -> None:
    assert await async_weight_readings(hass, ENTITY, dt_util.utcnow()) == []


@pytest.mark.usefixtures("recorder_mock")
async def test_the_start_snapshot_is_dated_at_the_window_start_not_today(hass: HomeAssistant, freezer) -> None:
    now = dt_util.utcnow()
    freezer.move_to(now - timedelta(days=60))
    hass.states.async_set(ENTITY, "83.0")
    await async_wait_recording_done(hass)
    freezer.move_to(now)

    (stamp, _), = await async_weight_readings(hass, ENTITY, now)

    assert stamp.date() < now.date() - timedelta(days=30)
