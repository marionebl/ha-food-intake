"""Tests for meal suggestions."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from homeassistant.util import dt as dt_util

from custom_components.food_intake.suggest import lighter_swap, normalise_food, suggest, time_band

TZ = dt_util.get_time_zone("Europe/Berlin")
NOW = datetime(2026, 11, 28, 12, 30, tzinfo=TZ)


@pytest.fixture(autouse=True)
def _tz():
    dt_util.set_default_time_zone(TZ)
    yield
    dt_util.set_default_time_zone(dt_util.UTC)


def entry(food, kcal, color="green", days_ago=1, hour=12, amount=1, unit="portion") -> dict:
    ts = (NOW - timedelta(days=days_ago)).replace(hour=hour, minute=0)
    return {"food": food, "kcal": kcal, "color": color, "amount": amount, "unit": unit, "ts": ts.isoformat()}


def test_normalise_food() -> None:
    assert normalise_food("  Lentil   Curry! ") == "lentil curry"


def test_time_bands() -> None:
    assert time_band(NOW.replace(hour=5)) == "other"
    assert time_band(NOW.replace(hour=6)) == "06-11"
    assert time_band(NOW.replace(hour=11)) == "11-15"
    assert time_band(NOW.replace(hour=15)) == "15-18"
    assert time_band(NOW.replace(hour=18)) == "18-23"
    assert time_band(NOW.replace(hour=23)) == "other"


def test_top_three_by_frequency_in_same_band() -> None:
    entries = (
        [entry("soup", 300, days_ago=d) for d in range(1, 6)]
        + [entry("salad", 250, days_ago=d) for d in range(1, 4)]
        + [entry("wrap", 400, days_ago=d) for d in range(1, 3)]
        + [entry("bowl", 450, days_ago=1)]
    )
    result = suggest(entries, 1000, NOW)
    assert [s["food"] for s in result] == ["soup", "salad", "wrap"]


def test_suggestion_shape_and_typical_values() -> None:
    entries = [
        entry("soup", 300, amount=1, unit="bowl", days_ago=1),
        entry("soup", 500, amount=2, unit="bowl", days_ago=2),
        entry("soup", 400, amount=1, unit="bowl", days_ago=3),
    ]
    assert suggest(entries, 1000, NOW) == [
        {"food": "soup", "typical_amount": 1, "typical_unit": "bowl", "typical_kcal": 400, "color": "green"}
    ]


def test_only_entries_in_the_same_band_count() -> None:
    entries = [entry("porridge", 300, hour=7, days_ago=d) for d in range(1, 5)] + [entry("soup", 300, days_ago=1)]
    assert [s["food"] for s in suggest(entries, 1000, NOW)] == ["soup"]


def test_foods_never_eaten_in_this_band_are_not_suggested() -> None:
    assert suggest([entry("porridge", 300, hour=7)], 1000, NOW) == []


def test_median_kcal_must_fit_remaining() -> None:
    entries = [entry("soup", 300), entry("soup", 300, days_ago=2), entry("burger", 900), entry("burger", 900, days_ago=2)]
    assert [s["food"] for s in suggest(entries, 500, NOW)] == ["soup"]


def test_colour_weight_orders_equal_frequency() -> None:
    entries = [
        entry("fries", 300, color="orange", days_ago=1),
        entry("pasta", 300, color="yellow", days_ago=1),
        entry("salad", 300, color="green", days_ago=1),
    ]
    assert [s["food"] for s in suggest(entries, 1000, NOW)] == ["salad", "pasta", "fries"]


def test_colour_weight_can_be_outweighed_by_frequency() -> None:
    entries = [entry("fries", 300, color="orange", days_ago=d) for d in range(1, 5)] + [entry("salad", 300, days_ago=1)]
    assert [s["food"] for s in suggest(entries, 1000, NOW)][0] == "fries"


def test_low_remaining_returns_green_only() -> None:
    entries = [entry("fries", 100, color="orange"), entry("pasta", 100, color="yellow"), entry("apple", 80)]
    assert [s["food"] for s in suggest(entries, 150, NOW)] == ["apple"]


def test_no_remaining_budget_gives_nothing() -> None:
    assert suggest([entry("apple", 80)], 0, NOW) == []
    assert suggest([entry("apple", 80)], -50, NOW) == []


def test_entries_older_than_60_days_are_ignored() -> None:
    assert suggest([entry("soup", 300, days_ago=61)], 1000, NOW) == []
    assert len(suggest([entry("soup", 300, days_ago=59)], 1000, NOW)) == 1


def test_names_are_grouped_after_normalising() -> None:
    entries = [entry("Soup", 300), entry("soup ", 300, days_ago=2)]
    assert len(suggest(entries, 1000, NOW)) == 1


def test_foods_already_logged_today_are_not_suggested() -> None:
    entries = [entry("soup", 300, days_ago=d) for d in range(1, 5)] + [
        entry("salad", 250, days_ago=1),
        entry("Soup ", 300, days_ago=0, hour=9),
    ]
    assert [s["food"] for s in suggest(entries, 1000, NOW)] == ["salad"]


def test_a_late_night_entry_belongs_to_yesterday_so_it_does_not_exclude() -> None:
    entries = [entry("soup", 300, days_ago=d) for d in range(1, 4)] + [entry("soup", 300, days_ago=0, hour=2)]
    assert [s["food"] for s in suggest(entries, 1000, NOW)] == ["soup"]


def test_orange_candidates_can_be_excluded() -> None:
    entries = [
        entry("fries", 300, color="orange", days_ago=1),
        entry("pasta", 300, color="yellow", days_ago=1),
        entry("salad", 300, color="green", days_ago=1),
    ]
    assert [s["food"] for s in suggest(entries, 1000, NOW, exclude_orange=True)] == ["salad", "pasta"]
    assert [s["food"] for s in suggest(entries, 1000, NOW)] == ["salad", "pasta", "fries"]


def _logged(food="fries", kcal=700, color="orange") -> dict:
    return {**entry(food, kcal, color, days_ago=0, hour=12), "id": "x"}


def test_lighter_swap_prefers_green_then_yellow_in_the_same_band() -> None:
    history = [
        entry("pasta", 400, "yellow"), entry("pasta", 400, "yellow", days_ago=2),
        entry("salad", 300, "green", days_ago=2),
        entry("porridge", 250, "green", hour=8),
    ]
    assert lighter_swap(history, _logged(), NOW)["food"] == "salad"
    assert lighter_swap(history[:2], _logged(), NOW)["food"] == "pasta"


def test_lighter_swap_excludes_the_food_just_logged_orange_and_heavier_foods() -> None:
    history = [
        entry("fries", 300, "green"),
        entry("burger", 600, "orange"),
        entry("stew", 900, "green"),
    ]
    assert lighter_swap(history, _logged(), NOW) is None


def test_lighter_swap_may_use_a_food_eaten_earlier_today() -> None:
    history = [entry("salad", 300, "green", days_ago=0, hour=9), entry("salad", 300, "green", hour=12)]
    assert lighter_swap(history, _logged(), NOW)["food"] == "salad"
