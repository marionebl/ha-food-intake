"""The target range moves its low end at half the speed of its high end."""

from __future__ import annotations

from datetime import date

import pytest

from homeassistant.core import HomeAssistant

from .conftest import call

pytestmark = pytest.mark.usefixtures("setup")


async def test_status_uses_the_new_range_for_position_and_deviation(hass: HomeAssistant, active: dict) -> None:
    active[date(2026, 11, 28)] = 600  # half of it, 300 kcal, is the bonus
    await call(hass, "log", food="x", kcal=1700, color="yellow")
    status = await call(hass, "status")
    assert (status["budget"], status["activity_bonus"]) == (2200, 300)
    assert (status["range_low"], status["range_high"]) == (1800, 2300)
    assert (status["range_position"], status["range_deviation"]) == ("below", -100)
    assert (status["to_range_low"], status["to_range_high"]) == (100, 600)
    assert status["remaining"] == 500


async def test_without_activity_the_range_is_as_before(hass: HomeAssistant) -> None:
    status = await call(hass, "status")
    assert (status["budget"], status["range_low"], status["range_high"]) == (1900, 1650, 2000)
