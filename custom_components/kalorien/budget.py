"""Adaptive calorie budget. Pure functions, no Home Assistant state."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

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

    tdee: float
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


def complete_days(daily: Mapping[date, int], today: date) -> dict[date, int]:
    """Days in the window that count as fully logged. Today never does."""
    first = today - timedelta(days=WINDOW_DAYS)
    return {
        day: kcal
        for day, kcal in daily.items()
        if first <= day < today and kcal >= MIN_COMPLETE_DAY_KCAL
    }


def compute_tdee(
    daily: Mapping[date, int],
    readings: Sequence[tuple[date, float]],
    today: date,
    start_tdee: float,
) -> TdeeEstimate:
    """Estimate TDEE from intake and weight trend, else fall back to the start value."""
    complete = complete_days(daily, today)
    days_used = len(complete)
    fallback = TdeeEstimate(start_tdee, "start", days_used)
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
    return TdeeEstimate(
        mean_intake - change * KCAL_PER_KG / days_between, "adaptive", days_used
    )


def blend_tdee(estimate: TdeeEstimate, previous: float | None) -> TdeeEstimate:
    """Smooth an adaptive estimate against the previous stored one."""
    if estimate.source != "adaptive" or previous is None:
        return estimate
    blended = NEW_ESTIMATE_WEIGHT * estimate.tdee + (1 - NEW_ESTIMATE_WEIGHT) * previous
    return replace(estimate, tdee=blended)


def compute_budget(tdee: float, goal_kg_per_week: float) -> int:
    """Daily budget for a weekly weight goal, within the safety limits."""
    budget = tdee + goal_kg_per_week * KCAL_PER_KG / 7
    budget = max(budget, tdee - MAX_DEFICIT)
    return round(max(budget, MIN_BUDGET))


def activity_bonus(active: float) -> int:
    raise NotImplementedError


def compute_base_budget(*a):
    raise NotImplementedError
