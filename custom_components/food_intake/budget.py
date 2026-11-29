"""Adaptive calorie budget. Pure functions, no Home Assistant state."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
import math
from datetime import date, datetime, timedelta

from .const import ACTIVE_ENERGY_FACTOR, WEEKDAYS
from .days import day_of

KCAL_PER_KG = 7700
EMA_ALPHA = 0.1
WINDOW_DAYS = 28
MIN_COMPLETE_DAYS = 14
MIN_WEIGHT_SPAN_DAYS = 14
MIN_COMPLETE_DAY_KCAL = 1000
NEW_ESTIMATE_WEIGHT = 0.7
MAX_DEFICIT = 750
MIN_BUDGET = 1500


@dataclass(frozen=True)
class TdeeEstimate:
    """A TDEE value, where it came from and how many complete days fed it."""

    tdee: float | None  # None until the adaptive estimate exists
    source: str
    days_used: int


def daily_last(readings: Iterable[tuple[datetime, float]]) -> list[tuple[date, float]]:
    """Keep the last reading of each tracking day, oldest first."""
    last: dict[date, float] = {}
    for ts, value in sorted(readings, key=lambda r: r[0]):
        last[day_of(ts)] = value
    return sorted(last.items())


def trend_weights(
    readings: Sequence[tuple[date, float]], end: date
) -> dict[date, float]:
    """Exponentially smoothed weight per day from the first reading to `end`.

    Days without a reading reuse the last weight (Hacker's Diet method).
    """
    if not readings:
        return {}
    by_day = dict(readings)
    day = min(by_day)
    weight = by_day[day]
    trend = weight
    result = {day: trend}
    while day < end:
        day += timedelta(days=1)
        weight = by_day.get(day, weight)
        trend += EMA_ALPHA * (weight - trend)
        result[day] = trend
    return result


def is_fast_day(day: date, weekdays: Collection[str], start: date | None) -> bool:
    """A fasting day: its weekday is selected and it is on or after the start date."""
    return WEEKDAYS[day.weekday()] in weekdays and (start is None or day >= start)


def complete_days(
    daily: Mapping[date, int],
    today: date,
    excluded: Collection[date] = (),
    fast: Collection[date] = (),
) -> dict[date, int]:
    """Days in the window that count as fully logged. Today and excluded days never do.

    A fast day counts with its real intake (0 if nothing was logged), whatever its size.
    """
    first = today - timedelta(days=WINDOW_DAYS)
    return {
        day: daily.get(day, 0)
        for day in sorted(set(daily) | set(fast))
        if first <= day < today
        and day not in excluded
        and (day in fast or daily.get(day, 0) >= MIN_COMPLETE_DAY_KCAL)
    }


def compute_tdee(
    daily: Mapping[date, int],
    readings: Sequence[tuple[date, float]],
    active: Mapping[date, float],
    today: date,
    excluded: Collection[date] = (),
    fast: Collection[date] = (),
) -> TdeeEstimate:
    """Energy use without activity from intake, weight trend and active energy.

    Source "start" (tdee None) when there is not enough data yet.
    """
    complete = complete_days(daily, today, excluded, fast)
    days_used = len(complete)
    fallback = TdeeEstimate(None, "start", days_used)
    window_start = today - timedelta(days=WINDOW_DAYS)
    in_window = [day for day, _ in readings if day >= window_start]
    if (
        days_used < MIN_COMPLETE_DAYS
        or not in_window
        or (max(in_window) - min(in_window)).days < MIN_WEIGHT_SPAN_DAYS
    ):
        return fallback

    end = today - timedelta(days=1)
    trend = trend_weights(readings, end)
    start = max(window_start, min(trend))
    days_between = (end - start).days
    if days_between <= 0:
        return fallback
    mean_intake = sum(complete.values()) / days_used
    change = trend[end] - trend[start]
    mean_active = sum(active.get(day, 0) for day in complete) / days_used
    return TdeeEstimate(
        mean_intake - change * KCAL_PER_KG / days_between - mean_active,
        "adaptive",
        days_used,
    )


def blend_tdee(estimate: TdeeEstimate, previous: float | None) -> TdeeEstimate:
    """Smooth an adaptive estimate against the previous stored one."""
    if estimate.tdee is None or previous is None:
        return estimate
    blended = NEW_ESTIMATE_WEIGHT * estimate.tdee + (1 - NEW_ESTIMATE_WEIGHT) * previous
    return replace(estimate, tdee=blended)


def compute_base_budget(
    tdee: float | None, goal_kg_per_week: float, start_budget: float
) -> int:
    """Daily budget without activity, within the safety limits."""
    if tdee is None:
        return round(start_budget)
    budget = tdee + goal_kg_per_week * KCAL_PER_KG / 7
    budget = max(budget, tdee - MAX_DEFICIT)
    return round(max(budget, MIN_BUDGET))


def activity_bonus(active: float) -> int:
    """Part of today's active energy that is added to the budget (halves round up)."""
    return math.floor(ACTIVE_ENERGY_FACTOR * active + 0.5)


def effective_goal(trend: float | None, target: float, goal: float) -> float:
    """The weekly goal, or 0 (maintenance) once the target weight is reached.

    A loss goal stops at or below the target, a gain goal at or above it.
    """
    if trend is None or goal == 0:
        return goal
    if (goal < 0 and trend <= target) or (goal > 0 and trend >= target):
        return 0.0
    return goal


def target_reached(trend: float | None, target: float, goal: float) -> bool:
    """True when a configured goal was stopped because the target is reached."""
    return trend is not None and goal != 0 and effective_goal(trend, target, goal) == 0


def to_target(trend: float | None, target: float, goal: float) -> float | None:
    """Trend minus target in kg; not below 0 unless the goal is a gain."""
    if trend is None:
        return None
    difference = round(trend - target, 1)
    return difference if goal > 0 else max(difference, 0.0)


def target_date(
    today: date, trend: float | None, target: float, goal: float
) -> date | None:
    """Day the target is reached at the effective goal, in whole weeks rounded up."""
    if trend is None or goal == 0:
        return None
    weeks = math.ceil(round(abs(trend - target) / abs(goal), 9))
    return today + timedelta(weeks=weeks)


def compute_range(base: int, bonus: int, below: float, above: float) -> tuple[int, int]:
    """Target range of a day: activity moves the low end at half the speed of the high end.

    The low end keeps the safety floor but never exceeds the budget (base plus bonus).
    """
    budget = base + bonus
    low = min(max(base + bonus / 2 - below, MIN_BUDGET), budget)
    return round(low), round(budget + above)


def range_position(eaten: float, low: float, high: float) -> str:
    """Where the intake is relative to the range."""
    return "below" if eaten < low else "above" if eaten > high else "in"
