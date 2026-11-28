"""Tests for the adaptive budget rules."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from homeassistant.util import dt as dt_util

from custom_components.food_intake.budget import (
    TdeeEstimate,
    blend_tdee,
    complete_days,
    activity_bonus,
    compute_base_budget,
    compute_tdee,
    daily_last,
    trend_weights,
)

TODAY = date(2026, 11, 28)


def days_back(n: int) -> date:
    return TODAY - timedelta(days=n)


def intake(days: range, kcal: int = 2000) -> dict[date, int]:
    return {days_back(n): kcal for n in days}


def test_trend_starts_at_first_reading_and_follows_with_alpha() -> None:
    readings = [(days_back(2), 80.0), (days_back(1), 79.0)]
    trend = trend_weights(readings, TODAY)
    assert trend[days_back(2)] == pytest.approx(80.0)
    assert trend[days_back(1)] == pytest.approx(79.9)


def test_trend_carries_last_weight_over_days_without_reading() -> None:
    readings = [(days_back(2), 80.0), (days_back(1), 79.0)]
    trend = trend_weights(readings, TODAY)
    assert trend[TODAY] == pytest.approx(79.9 + 0.1 * (79.0 - 79.9))


def test_trend_of_nothing_is_empty() -> None:
    assert trend_weights([], TODAY) == {}


def test_daily_last_keeps_last_reading_per_day() -> None:
    tz = dt_util.get_default_time_zone()
    readings = [
        (datetime(2026, 11, 27, 8, tzinfo=tz), 80.4),
        (datetime(2026, 11, 27, 20, tzinfo=tz), 80.0),
        (datetime(2026, 11, 28, 8, tzinfo=tz), 79.8),
    ]
    assert daily_last(readings) == [(date(2026, 11, 27), 80.0), (date(2026, 11, 28), 79.8)]


def test_complete_days_skip_today_partial_days_and_old_days() -> None:
    daily = {
        TODAY: 2500,
        days_back(1): 2000,
        days_back(2): 999,
        days_back(3): 1000,
        days_back(28): 1800,
        days_back(29): 1800,
    }
    assert complete_days(daily, TODAY) == {
        days_back(1): 2000,
        days_back(3): 1000,
        days_back(28): 1800,
    }


def steady_readings(span: int, kg: float = 80.0) -> list[tuple[date, float]]:
    return [(days_back(n), kg) for n in range(span, -1, -1)]


def test_adaptive_tdee_equals_intake_when_weight_is_flat() -> None:
    est = compute_tdee(intake(range(1, 21)), steady_readings(20), {}, TODAY)
    assert est == TdeeEstimate(tdee=pytest.approx(2000), source="adaptive", days_used=20)


def test_adaptive_tdee_is_higher_than_intake_when_losing_weight() -> None:
    readings = [(days_back(n), 82.0 - (27 - n) * 0.05) for n in range(27, -1, -1)]
    est = compute_tdee(intake(range(1, 28)), readings, {}, TODAY)
    trend = trend_weights(readings, TODAY)
    start, end = days_back(27), days_back(1)
    expected = 2000 - (trend[end] - trend[start]) * 7700 / 26
    assert est.source == "adaptive"
    assert est.tdee > 2000
    assert est.tdee == pytest.approx(expected)


def test_adaptive_tdee_is_lower_than_intake_when_gaining_weight() -> None:
    readings = [(days_back(n), 80.0 + (27 - n) * 0.05) for n in range(27, -1, -1)]
    est = compute_tdee(intake(range(1, 28)), readings, {}, TODAY)
    assert est.tdee < 2000


def test_fewer_than_14_complete_days_falls_back_to_start() -> None:
    est = compute_tdee(intake(range(1, 14)), steady_readings(20), {}, TODAY)
    assert est == TdeeEstimate(tdee=None, source="start", days_used=13)


def test_partial_days_do_not_count_towards_the_14() -> None:
    daily = intake(range(1, 14)) | {days_back(14): 600}
    est = compute_tdee(daily, steady_readings(20), {}, TODAY)
    assert est.source == "start"


def test_weight_span_below_14_days_falls_back_to_start() -> None:
    est = compute_tdee(intake(range(1, 21)), steady_readings(13), {}, TODAY)
    assert est.source == "start"
    assert est.days_used == 20


def test_readings_older_than_the_window_do_not_count_for_the_span() -> None:
    # Two readings 14 days apart but only one inside the 28 day window.
    readings = [(days_back(40), 80.0), (days_back(27), 80.0)]
    est = compute_tdee(intake(range(1, 21)), readings, {}, TODAY)
    assert est.source == "start"


def test_no_weight_readings_falls_back_to_start() -> None:
    est = compute_tdee(intake(range(1, 21)), [], {}, TODAY)
    assert est == TdeeEstimate(tdee=None, source="start", days_used=20)


def test_blend_weights_new_estimate_70_percent() -> None:
    est = TdeeEstimate(tdee=2200, source="adaptive", days_used=20)
    assert blend_tdee(est, 2000).tdee == pytest.approx(0.7 * 2200 + 0.3 * 2000)


def test_blend_without_previous_keeps_adaptive() -> None:
    est = TdeeEstimate(tdee=2200, source="adaptive", days_used=20)
    assert blend_tdee(est, None) == est


def test_blend_leaves_start_estimate_alone() -> None:
    est = TdeeEstimate(tdee=None, source="start", days_used=3)
    assert blend_tdee(est, 2000) == est


def test_adaptive_tdee_subtracts_mean_active_energy_of_the_complete_days() -> None:
    active = {days_back(n): 400.0 for n in range(1, 21)}
    est = compute_tdee(intake(range(1, 21)), steady_readings(20), active, TODAY)
    assert est.tdee == pytest.approx(1600)


def test_days_without_active_energy_count_as_zero_in_the_mean() -> None:
    active = {days_back(n): 400.0 for n in range(1, 11)}
    est = compute_tdee(intake(range(1, 21)), steady_readings(20), active, TODAY)
    assert est.tdee == pytest.approx(1800)


def test_active_energy_of_incomplete_days_and_today_is_ignored() -> None:
    daily = intake(range(1, 21)) | {days_back(21): 500}
    active = {days_back(21): 900.0, TODAY: 900.0}
    est = compute_tdee(daily, steady_readings(24), active, TODAY)
    assert est.tdee == pytest.approx(2000)


def test_base_budget_applies_goal_to_the_adaptive_value() -> None:
    assert compute_base_budget(1800, -0.25, 1900) == 1525


def test_base_budget_rounds_to_int() -> None:
    assert compute_base_budget(1833.3, -0.25, 1900) == 1558
    assert isinstance(compute_base_budget(1833.3, -0.25, 1900), int)


def test_base_budget_allows_surplus_goal() -> None:
    assert compute_base_budget(1800, 0.5, 1900) == 2350


def test_deficit_is_capped_at_750() -> None:
    assert compute_base_budget(2800, -1.0, 1900) == 2050


def test_base_budget_never_below_1500() -> None:
    assert compute_base_budget(2000, -1.0, 1900) == 1500
    assert compute_base_budget(1600, -0.25, 1900) == 1500


def test_without_adaptive_value_base_budget_is_the_start_budget() -> None:
    assert compute_base_budget(None, -0.5, 1900) == 1900
    assert compute_base_budget(None, -0.5, 1400) == 1400


@pytest.mark.parametrize(("active", "bonus"), [(0, 0), (344, 172), (300.0, 150), (1000, 500)])
def test_activity_bonus_is_half_of_active_energy(active: float, bonus: int) -> None:
    assert activity_bonus(active) == bonus
    assert isinstance(activity_bonus(active), int)
