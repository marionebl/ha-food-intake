"""Tests for food_intake.status and the adaptive budget wiring."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from homeassistant.core import HomeAssistant


from .conftest import call, local

pytestmark = pytest.mark.usefixtures("setup")


async def test_empty_day_uses_start_budget(hass: HomeAssistant) -> None:
    status = await call(hass, "status")
    assert status["date"] == "2026-11-28"
    assert status["tdee"] is None
    assert status["tdee_source"] == "start"
    assert status["base_budget"] == 1900
    assert status["activity_bonus"] == 0
    assert status["active_energy"] == 0
    assert status["budget"] == 1900
    assert status["eaten"] == 0
    assert status["remaining"] == 1900
    assert status["colors"] == {"green": 0, "yellow": 0, "orange": 0}
    assert status["entries"] == []
    assert status["trend_weight"] is None
    assert status["suggestions"] == []
    assert status["speech"] == "Nothing logged yet today. Your budget is 1900 kcal."


async def test_status_sums_colours_and_remaining(hass: HomeAssistant) -> None:
    await call(hass, "log", food="salad", kcal=300, color="green")
    await call(hass, "log", food="pasta", kcal=600, color="yellow")
    await call(hass, "log", food="fries", kcal=500, color="orange")

    status = await call(hass, "status")
    assert status["eaten"] == 1400
    assert status["remaining"] == 500
    assert status["colors"] == {"green": 300, "yellow": 600, "orange": 500}
    assert [e["food"] for e in status["entries"]] == ["salad", "pasta", "fries"]
    assert status["speech"].startswith("You've had 1400 kcal so far and have 500 kcal left today.")


async def test_remaining_can_be_negative(hass: HomeAssistant) -> None:
    resp = await call(hass, "log", food="feast", kcal=3000, color="yellow")
    assert resp["today"]["remaining"] == -1100
    assert "1100 kcal above today's budget" in resp["speech"]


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
    assert status["base_budget"] == pytest.approx(1725, abs=1)
    assert status["budget"] == status["base_budget"]
    assert status["trend_weight"] == pytest.approx(80.0)


async def test_not_enough_weight_data_keeps_start_tdee(hass: HomeAssistant, weights: list) -> None:
    _steady_weights(weights, days=10)
    await _seed(hass, range(1, 21))
    status = await call(hass, "status")
    assert status["tdee_source"] == "start"
    assert status["tdee"] is None
    assert status["base_budget"] == 1900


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
    assert status["base_budget"] == 1500
    assert status["budget"] == 1500


async def test_half_of_todays_active_energy_is_added(hass: HomeAssistant, active: dict) -> None:
    active[date(2026, 11, 28)] = 440
    status = await call(hass, "status")
    assert status["active_energy"] == 440
    assert status["activity_bonus"] == 220
    assert status["base_budget"] == 1900
    assert status["budget"] == 2120
    assert status["remaining"] == 2120
    assert status["speech"] == "Nothing logged yet today. Your budget today is 2120 kcal, including 220 kcal from your activity."


async def test_remaining_and_log_speech_use_the_budget_with_bonus(hass: HomeAssistant, active: dict) -> None:
    active[date(2026, 11, 28)] = 440
    resp = await call(hass, "log", food="soup", kcal=500, color="green")
    assert resp["today"]["remaining"] == 1620
    assert resp["speech"].startswith("Logged: soup, 500 kcal. You have 1620 kcal left today.")
    assert "including 220 kcal from your activity" in (await call(hass, "status"))["speech"]


async def test_stale_value_from_yesterday_gives_no_bonus(hass: HomeAssistant, active: dict) -> None:
    # The sensor still shows yesterday's final 344 until the first sync after midnight.
    active[date(2026, 11, 27)] = 344
    status = await call(hass, "status")
    assert status["active_energy"] == 0
    assert status["activity_bonus"] == 0
    assert status["budget"] == 1900
    assert "activity" not in status["speech"]


async def test_past_day_uses_that_days_active_energy(hass: HomeAssistant, active: dict) -> None:
    active[date(2026, 11, 27)] = 344
    status = await call(hass, "status", date="2026-11-27")
    assert (status["active_energy"], status["activity_bonus"], status["budget"]) == (344, 172, 2072)


async def test_adaptive_base_subtracts_mean_active_energy(hass: HomeAssistant, weights: list, active: dict) -> None:
    _steady_weights(weights)
    for n in range(1, 21):
        active[(local(2026, 11, 28) - timedelta(days=n)).date()] = 200
    active[date(2026, 11, 28)] = 100
    await _seed(hass, range(1, 21))

    status = await call(hass, "status")

    assert status["tdee_source"] == "adaptive"
    assert status["tdee"] == pytest.approx(1800, abs=1)
    assert status["base_budget"] == pytest.approx(1525, abs=1)  # 1800 - 275 (goal -0.25)
    assert status["activity_bonus"] == 50
    assert status["budget"] == pytest.approx(1575, abs=1)


def _trend_at(weights: list, kg: float) -> None:
    _steady_weights(weights, days=3, kg=kg)


async def test_target_fields_without_a_trend(hass: HomeAssistant) -> None:
    status = await call(hass, "status")
    assert status["target_weight"] == 70
    assert status["effective_goal"] == -0.25
    assert status["to_target"] is None
    assert status["target_date"] is None


async def test_target_fields_with_a_trend(hass: HomeAssistant, weights: list) -> None:
    _trend_at(weights, 85.5)
    status = await call(hass, "status")
    assert status["trend_weight"] == pytest.approx(85.5)
    assert status["to_target"] == 15.5
    assert status["effective_goal"] == -0.25
    assert status["target_date"] == (date(2026, 11, 28) + timedelta(weeks=62)).isoformat()
    assert "target weight" not in status["speech"]


async def test_base_budget_above_target_uses_the_configured_goal(hass: HomeAssistant, weights: list) -> None:
    _steady_weights(weights)  # 80 kg is above the 70 kg target
    await _seed(hass, range(1, 21))
    assert (await call(hass, "status"))["base_budget"] == pytest.approx(1725, abs=1)



async def test_base_budget_at_target_uses_zero_goal(hass: HomeAssistant, weights: list) -> None:
    _steady_weights(weights, kg=69.0)
    await _seed(hass, range(1, 21))
    await _seed(hass, range(0, 1))  # a log today, so the speech has the status sentence

    status = await call(hass, "status")

    assert status["trend_weight"] == pytest.approx(69.0)
    assert status["effective_goal"] == 0
    assert status["to_target"] == 0
    assert status["target_date"] is None
    assert status["tdee"] == pytest.approx(2000, abs=1)
    assert status["base_budget"] == pytest.approx(2000, abs=1)
    assert status["speech"].endswith("You're at your target weight; the budget now keeps it steady.")


async def _lunch_history(hass: HomeAssistant, food: str, kcal: int, color: str, days: range) -> None:
    for n in days:
        day = (local(2026, 11, 28) - timedelta(days=n)).date().isoformat()
        await call(hass, "log", food=food, kcal=kcal, color=color, when=f"{day}T12:10:00")


async def test_logged_orange_food_is_not_suggested_again_right_after_the_green_hint(hass: HomeAssistant) -> None:
    # The live case: rye bread with butter and cheese, orange, 520 kcal.
    await _lunch_history(hass, "rye bread with butter and cheese", 520, "orange", range(1, 5))
    await call(hass, "log", food="rye bread with butter and cheese", kcal=520, color="orange")

    status = await call(hass, "status")

    assert "green-heavy next meal fills you up for fewer calories" in status["speech"]
    assert status["suggestions"] == []
    assert "idea that fits" not in status["speech"]
    assert "rye bread" not in status["speech"]


async def test_suggestion_after_the_orange_hint_is_not_orange_and_not_eaten_today(hass: HomeAssistant) -> None:
    await _lunch_history(hass, "rye bread with butter and cheese", 520, "orange", range(1, 5))
    await _lunch_history(hass, "fries", 400, "orange", range(1, 3))
    await _lunch_history(hass, "lentil salad", 300, "green", range(1, 3))
    await call(hass, "log", food="rye bread with butter and cheese", kcal=520, color="orange")

    status = await call(hass, "status")

    assert [s["food"] for s in status["suggestions"]] == ["lentil salad"]
    assert "An idea that fits: lentil salad (about 300 kcal)." in status["speech"]


async def test_orange_suggestions_remain_when_the_day_is_not_orange_heavy(hass: HomeAssistant) -> None:
    await _lunch_history(hass, "fries", 400, "orange", range(1, 3))
    await call(hass, "log", food="salad", kcal=600, color="green")

    status = await call(hass, "status")

    assert [s["food"] for s in status["suggestions"]] == ["fries"]
    assert "green-heavy" not in status["speech"]
