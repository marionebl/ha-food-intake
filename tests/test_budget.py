"""Tests for the adaptive budget rules."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from homeassistant.util import dt as dt_util

from custom_components.kalorien.budget import (
    TdeeEstimate,
    blend_tdee,
    complete_days,
    compute_budget,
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
    est = compute_tdee(intake(range(1, 21)), steady_readings(20), TODAY, 2500)
    assert est == TdeeEstimate(tdee=pytest.approx(2000), source="adaptive", days_used=20)


def test_adaptive_tdee_is_higher_than_intake_when_losing_weight() -> None:
    readings = [(days_back(n), 82.0 - (27 - n) * 0.05) for n in range(27, -1, -1)]
    est = compute_tdee(intake(range(1, 28)), readings, TODAY, 2500)
    trend = trend_weights(readings, TODAY)
    start, end = days_back(27), days_back(1)
    expected = 2000 - (trend[end] - trend[start]) * 7700 / 26
    assert est.source == "adaptive"
    assert est.tdee > 2000
    assert est.tdee == pytest.approx(expected)


def test_adaptive_tdee_is_lower_than_intake_when_gaining_weight() -> None:
    readings = [(days_back(n), 80.0 + (27 - n) * 0.05) for n in range(27, -1, -1)]
    est = compute_tdee(intake(range(1, 28)), readings, TODAY, 2500)
    assert est.tdee < 2000


def test_fewer_than_14_complete_days_falls_back_to_start() -> None:
    est = compute_tdee(intake(range(1, 14)), steady_readings(20), TODAY, 2500)
    assert est == TdeeEstimate(tdee=2500, source="start", days_used=13)


def test_partial_days_do_not_count_towards_the_14() -> None:
    daily = intake(range(1, 14)) | {days_back(14): 600}
    est = compute_tdee(daily, steady_readings(20), TODAY, 2500)
    assert est.source == "start"


def test_weight_span_below_14_days_falls_back_to_start() -> None:
    est = compute_tdee(intake(range(1, 21)), steady_readings(13), TODAY, 2500)
    assert est.source == "start"
    assert est.days_used == 20


def test_readings_older_than_the_window_do_not_count_for_the_span() -> None:
    # Two readings 14 days apart but only one inside the 28 day window.
    readings = [(days_back(40), 80.0), (days_back(27), 80.0)]
    est = compute_tdee(intake(range(1, 21)), readings, TODAY, 2500)
    assert est.source == "start"


def test_no_weight_readings_falls_back_to_start() -> None:
    est = compute_tdee(intake(range(1, 21)), [], TODAY, 2500)
    assert est == TdeeEstimate(tdee=2500, source="start", days_used=20)


def test_blend_weights_new_estimate_70_percent() -> None:
    est = TdeeEstimate(tdee=2200, source="adaptive", days_used=20)
    assert blend_tdee(est, 2000).tdee == pytest.approx(0.7 * 2200 + 0.3 * 2000)


def test_blend_without_previous_keeps_adaptive() -> None:
    est = TdeeEstimate(tdee=2200, source="adaptive", days_used=20)
    assert blend_tdee(est, None) == est


def test_blend_leaves_start_estimate_alone() -> None:
    est = TdeeEstimate(tdee=2500, source="start", days_used=3)
    assert blend_tdee(est, 2000) == est


def test_budget_applies_goal() -> None:
    assert compute_budget(2500, -0.25) == 2225


def test_budget_rounds_to_int() -> None:
    assert compute_budget(2333.3, -0.25) == 2058
    assert isinstance(compute_budget(2333.3, -0.25), int)


def test_budget_allows_surplus_goal() -> None:
    assert compute_budget(2500, 0.5) == 3050


def test_deficit_is_capped_at_750() -> None:
    assert compute_budget(2800, -1.0) == 2050


def test_budget_never_below_1500() -> None:
    assert compute_budget(2000, -1.0) == 1500
    assert compute_budget(1600, -0.25) == 1500
