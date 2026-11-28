"""Tests for kalorien.status and the adaptive budget wiring."""

from __future__ import annotations

from datetime import timedelta

import pytest

from homeassistant.core import HomeAssistant

from custom_components.kalorien.budget import trend_weights

from .conftest import FakeAI, call, local

pytestmark = pytest.mark.usefixtures("setup")


async def test_empty_day_uses_start_tdee(hass: HomeAssistant) -> None:
    status = await call(hass, "status")
    assert status["date"] == "2026-11-28"
    assert status["tdee"] == 2500
    assert status["tdee_source"] == "start"
    assert status["budget"] == 2225
    assert status["eaten"] == 0
    assert status["remaining"] == 2225
    assert status["colors"] == {"green": 0, "yellow": 0, "orange": 0}
    assert status["entries"] == []
    assert status["trend_weight"] is None
    assert status["suggestions"] == []
    assert status["speech"] == "Nothing logged yet today. Your budget is 2225 kcal."


async def test_status_sums_colours_and_remaining(hass: HomeAssistant) -> None:
    await call(hass, "log", food="salad", kcal=300, color="green")
    await call(hass, "log", food="pasta", kcal=600, color="yellow")
    await call(hass, "log", food="fries", kcal=500, color="orange")

    status = await call(hass, "status")
    assert status["eaten"] == 1400
    assert status["remaining"] == 825
    assert status["colors"] == {"green": 300, "yellow": 600, "orange": 500}
    assert [e["food"] for e in status["entries"]] == ["salad", "pasta", "fries"]
    assert status["speech"].startswith("You've had 1400 kcal so far and have 825 kcal left today.")


async def test_remaining_can_be_negative(hass: HomeAssistant) -> None:
    resp = await call(hass, "log", food="feast", kcal=3000, color="yellow")
    assert resp["today"]["remaining"] == -775
    assert "775 kcal above today's budget" in resp["speech"]


async def test_status_for_a_past_day_has_no_suggestions(hass: HomeAssistant) -> None:
    status = await call(hass, "status", date="2026-11-20")
    assert status["date"] == "2026-11-20"
    assert status["suggestions"] == []


async def test_suggestions_come_from_own_history_and_reach_the_speech(hass: HomeAssistant) -> None:
    for days_ago in range(1, 5):
        day = (local(2026, 11, 28) - timedelta(days=days_ago)).date().isoformat()
        await call(hass, "log", food="porridge", amount=1, unit="bowl", kcal=350, color="green",
                   when=f"{day}T12:10:00")
    await call(hass, "log", food="toast", kcal=200, color="yellow", when="2026-11-28T09:00:00")

    status = await call(hass, "status")
    assert status["suggestions"] == [
        {"food": "porridge", "typical_amount": 1.0, "typical_unit": "bowl", "typical_kcal": 350, "color": "green"}
    ]
    assert "porridge (about 350 kcal)" in status["speech"]


def _steady_weights(weights: list, days: int = 28, kg: float = 80.0) -> None:
    for n in range(days, -1, -1):
        weights.append((local(2026, 11, 28, 7) - timedelta(days=n), kg))


async def _seed(hass: HomeAssistant, days: range, kcal: int = 2000) -> None:
    for n in days:
        day = (local(2026, 11, 28) - timedelta(days=n)).date().isoformat()
        await call(hass, "log", food="day total", kcal=kcal, color="yellow", when=f"{day}T12:00:00")


async def test_adaptive_tdee_when_enough_data(hass: HomeAssistant, weights: list) -> None:
    _steady_weights(weights)
    await _seed(hass, range(1, 21))

    status = await call(hass, "status")
    assert status["tdee_source"] == "adaptive"
    assert status["tdee"] == pytest.approx(2000, abs=1)
    assert status["budget"] == pytest.approx(1725, abs=1)
    assert status["trend_weight"] == pytest.approx(80.0)


async def test_not_enough_weight_data_keeps_start_tdee(hass: HomeAssistant, weights: list) -> None:
    _steady_weights(weights, days=10)
    await _seed(hass, range(1, 21))
    assert (await call(hass, "status"))["tdee_source"] == "start"


async def test_trend_weight_is_the_smoothed_value(hass: HomeAssistant, weights: list) -> None:
    weights.extend([(local(2026, 11, 27, 7), 80.0), (local(2026, 11, 28, 7), 79.0)])
    status = await call(hass, "status")
    assert status["trend_weight"] == pytest.approx(79.9)


async def test_tdee_is_blended_once_per_day(hass: HomeAssistant, weights: list, freezer) -> None:
    _steady_weights(weights, days=29)
    await _seed(hass, range(1, 21))
    first = (await call(hass, "status"))["tdee"]

    # More data on the same day changes nothing: the value is fixed once per day.
    await _seed(hass, range(21, 24), kcal=3000)
    assert (await call(hass, "status"))["tdee"] == first

    freezer.tick(timedelta(days=1))
    await _seed(hass, range(0, 1), kcal=3000)  # yesterday for the new day
    second = await call(hass, "status")
    mean_all = (20 * 2000 + 3 * 3000 + 3000) / 24
    assert second["tdee_source"] == "adaptive"
    assert second["tdee"] == pytest.approx(0.7 * mean_all + 0.3 * first, abs=1)


async def test_budget_respects_limits(hass: HomeAssistant, weights: list) -> None:
    _steady_weights(weights)
    await _seed(hass, range(1, 21), kcal=1600)
    status = await call(hass, "status")
    assert status["tdee"] == pytest.approx(1600, abs=1)
    assert status["budget"] == 1500
