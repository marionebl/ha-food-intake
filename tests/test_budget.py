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
    effective_goal,
    target_date,
    target_reached,
    to_target,
    compute_base_budget,
    is_fast_day,
    compute_range,
    range_position,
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


@pytest.mark.parametrize(("active", "bonus"), [(0, 0), (344, 172), (300.0, 150), (1000, 500), (53, 27), (1, 1), (3, 2), (513, 257)])
def test_activity_bonus_is_half_of_active_energy(active: float, bonus: int) -> None:
    assert activity_bonus(active) == bonus
    assert isinstance(activity_bonus(active), int)


@pytest.mark.parametrize(
    ("trend", "target", "goal", "expected"),
    [
        (None, 70, -0.5, -0.5),  # no trend: the configured goal
        (85.5, 70, -0.5, -0.5),  # still above target
        (70.0, 70, -0.5, 0),  # at target: maintenance
        (69.2, 70, -0.5, 0),  # below target: maintenance
        (80, 70, 0, 0),  # no goal stays no goal
        (65, 70, 0.25, 0.25),  # gain goal below target keeps gaining
        (70, 70, 0.25, 0),  # gain goal reached
        (72, 70, 0.25, 0),  # gain goal passed
    ],
)
def test_effective_goal(trend: float | None, target: float, goal: float, expected: float) -> None:
    assert effective_goal(trend, target, goal) == expected


def test_target_reached_only_when_a_goal_was_stopped() -> None:
    assert target_reached(69.0, 70, -0.5) is True
    assert target_reached(70.0, 70, -0.5) is True
    assert target_reached(85.0, 70, -0.5) is False
    assert target_reached(None, 70, -0.5) is False
    assert target_reached(69.0, 70, 0) is False


def test_to_target_is_trend_minus_target_rounded_to_a_tenth() -> None:
    assert to_target(85.46, 70, -0.5) == 15.5
    assert to_target(None, 70, -0.5) is None


def test_to_target_is_never_below_zero_for_a_loss_goal() -> None:
    assert to_target(68.0, 70, -0.5) == 0
    assert to_target(68.0, 70, 0) == 0


def test_to_target_for_a_gain_goal_is_negative_until_reached() -> None:
    assert to_target(65.0, 70, 0.25) == -5.0


def test_target_date_counts_whole_weeks_rounded_up() -> None:
    assert target_date(TODAY, 80.2, 70, -0.5) == TODAY + timedelta(weeks=21)  # 20.4 weeks
    assert target_date(TODAY, 85.5, 70, -0.5) == TODAY + timedelta(weeks=31)  # exactly 31


def test_target_date_works_for_a_gain_goal() -> None:
    assert target_date(TODAY, 65.0, 70, 0.25) == TODAY + timedelta(weeks=20)


def test_target_date_is_unknown_without_trend_or_with_stopped_goal() -> None:
    assert target_date(TODAY, None, 70, -0.5) is None
    assert target_date(TODAY, 69.0, 70, effective_goal(69.0, 70, -0.5)) is None
    assert target_date(TODAY, 80.0, 70, 0) is None


def test_excluded_days_are_never_complete() -> None:
    daily = {days_back(1): 2000, days_back(2): 2000, days_back(3): 2000}
    assert complete_days(daily, TODAY, {days_back(2)}) == {days_back(1): 2000, days_back(3): 2000}
    assert complete_days(daily, TODAY, set()) == daily


def test_excluded_day_with_high_intake_does_not_move_the_adaptive_tdee() -> None:
    daily = {**intake(range(1, 21)), days_back(21): 6000}
    readings = steady_readings(28)
    assert compute_tdee(daily, readings, {}, TODAY).tdee > 2100
    est = compute_tdee(daily, readings, {}, TODAY, {days_back(21)})
    assert est == TdeeEstimate(tdee=pytest.approx(2000), source="adaptive", days_used=20)


def test_excluding_days_can_drop_below_the_14_day_minimum() -> None:
    est = compute_tdee(intake(range(1, 15)), steady_readings(20), {}, TODAY, {days_back(5)})
    assert est.tdee is None and est.source == "start" and est.days_used == 13


def test_range_is_below_and_above_the_budget() -> None:
    assert compute_range(1900, 0, 250, 100) == (1650, 2000)


def test_activity_moves_the_low_end_at_half_the_speed_of_the_high_end() -> None:
    assert compute_range(1900, 300, 250, 100) == (1800, 2300)  # before: (1950, 2300)
    assert compute_range(1900, 100, 250, 100) == (1700, 2100)


def test_range_low_never_goes_below_the_1500_floor() -> None:
    assert compute_range(1600, 0, 250, 100) == (1500, 1700)
    assert compute_range(1600, 100, 250, 100) == (1500, 1800)


def test_range_low_is_clamped_to_the_budget_when_the_floor_lifts_it_above() -> None:
    assert compute_range(1400, 0, 250, 100) == (1400, 1500)
    assert compute_range(1400, 100, 250, 100) == (1500, 1600)  # the budget is 1500, so the floor equals it


def test_range_low_is_never_above_the_budget() -> None:
    for base in (1300, 1500, 1900):
        for bonus in (0, 50, 400):
            for below in (0, 250):
                low, high = compute_range(base, bonus, below, 100)
                assert low <= base + bonus <= high


def test_range_without_margins() -> None:
    assert compute_range(1900, 0, 0, 0) == (1900, 1900)
    assert compute_range(1900, 200, 0, 0) == (2000, 2100)


@pytest.mark.parametrize(
    ("eaten", "position"),
    [(0, "below"), (1649, "below"), (1650, "in"), (1800, "in"), (2000, "in"), (2001, "above")],
)
def test_range_position(eaten: int, position: str) -> None:
    assert range_position(eaten, 1650, 2000) == position


SUNDAY = date(2026, 12, 6)


@pytest.mark.parametrize(
    ("day", "weekdays", "start", "expected"),
    [
        (SUNDAY, ["sun"], SUNDAY, True),
        (date(2026, 11, 29), ["sun"], SUNDAY, False),  # a Sunday before the start
        (date(2026, 12, 7), ["sun"], SUNDAY, False),  # Monday
        (date(2026, 12, 13), ["sun"], SUNDAY, True),
        (date(2026, 11, 29), ["sun"], None, True),  # no start: no lower bound
        (SUNDAY, [], SUNDAY, False),
        (date(2026, 12, 7), ["sun", "mon"], None, True),
    ],
)
def test_is_fast_day(day: date, weekdays: list[str], start: date | None, expected: bool) -> None:
    assert is_fast_day(day, weekdays, start) is expected


def test_a_fast_day_with_no_intake_is_a_complete_day() -> None:
    daily = {days_back(1): 2000}
    assert complete_days(daily, TODAY, fast={days_back(2)}) == {days_back(1): 2000, days_back(2): 0}


def test_a_fast_day_counts_with_its_real_intake_below_1000() -> None:
    daily = {days_back(1): 2000, days_back(2): 300}
    assert complete_days(daily, TODAY, fast={days_back(2)}) == daily


def test_an_excluded_fast_day_is_ignored() -> None:
    daily = {days_back(1): 2000}
    assert complete_days(daily, TODAY, {days_back(2)}, {days_back(2)}) == {days_back(1): 2000}


def test_a_day_below_1000_that_is_not_a_fast_day_is_still_ignored() -> None:
    daily = {days_back(1): 2000, days_back(2): 300, days_back(3): 0}
    assert complete_days(daily, TODAY, fast={days_back(3)}) == {days_back(1): 2000, days_back(3): 0}


def test_fast_days_outside_the_window_and_today_do_not_count() -> None:
    assert complete_days({}, TODAY, fast={TODAY, days_back(29), days_back(28)}) == {days_back(28): 0}


def test_a_fast_day_with_zero_intake_goes_into_the_adaptive_mean() -> None:
    daily = intake(range(1, 21))
    del daily[days_back(7)]
    readings = steady_readings(28)
    plain = compute_tdee(daily, readings, {}, TODAY)
    fasting = compute_tdee(daily, readings, {}, TODAY, fast={days_back(7)})
    assert plain == TdeeEstimate(tdee=pytest.approx(2000), source="adaptive", days_used=19)
    assert fasting == TdeeEstimate(tdee=pytest.approx(1900), source="adaptive", days_used=20)
    excluded = compute_tdee(daily, readings, {}, TODAY, {days_back(7)}, {days_back(7)})
    assert excluded == plain
