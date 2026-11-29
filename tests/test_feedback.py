"""Tests for the feedback texts."""

from __future__ import annotations

import re

import pytest

from custom_components.food_intake import feedback

BANNED = ["bad", "fail", "cheat", "guilty", "too much", "warning", "naughty", "sin", "forbidden", "junk", "overate", "binge"]


def status(
    remaining: int, *, green=0, yellow=0, orange=0, suggestions=None, bonus=0, reached=False, fast=False
) -> dict:
    """Day status with a range of 250 below to 100 above the budget (budget = eaten + remaining)."""
    eaten = green + yellow + orange
    low, high = eaten + remaining - 250, eaten + remaining + 100
    return {
        "budget": eaten + remaining,
        "range_low": low,
        "range_high": high,
        "range_position": "fasting" if fast else "below" if eaten < low else "above" if eaten > high else "in",
        "fast_day": fast,
        "to_range_low": max(0, low - eaten),
        "to_range_high": high - eaten,
        "eaten": eaten,
        "remaining": remaining,
        "colors": {"green": green, "yellow": yellow, "orange": orange},
        "suggestions": suggestions or [],
        "activity_bonus": bonus,
        "target_reached": reached,
    }


def entry(food: str, kcal: int, color: str = "yellow", id: str = "e1") -> dict:
    return {"food": food, "kcal": kcal, "color": color, "id": id}


def test_log_under_budget() -> None:
    text = feedback.log_speech(entry("lentil curry", 520), status(780, green=520))
    assert text == "Logged: lentil curry, 520 kilocalories. 780 kilocalories left today."


def test_thousands_have_a_comma() -> None:
    text = feedback.log_speech(entry("tea", 20), status(1170, yellow=20))
    assert text == "Logged: tea, 20 kilocalories. 1,170 kilocalories left today."


def test_log_over_budget() -> None:
    text = feedback.log_speech(entry("pizza", 900), status(-250, green=1500, orange=900))
    assert text == "Logged: pizza, 900 kilocalories. You're 250 kilocalories over today."


def test_log_at_the_budget() -> None:
    text = feedback.log_speech(entry("soup", 300), status(0, green=300))
    assert text == "Logged: soup, 300 kilocalories. 0 kilocalories left today."


def test_one_kilocalorie_left_is_singular() -> None:
    assert feedback.log_speech(entry("mint", 1), status(1)).endswith(" 1 kilocalorie left today.")


def test_no_range_numbers_in_the_log_speech() -> None:
    text = feedback.log_speech(entry("pasta", 400), status(800, yellow=400))
    for word in ("Room", "range", "trend"):
        assert word not in text


def test_mostly_orange_day_mentions_green_heavy_next_meal() -> None:
    text = feedback.log_speech(entry("fries", 700), status(500, green=100, orange=700))
    assert "green-heavy next meal fills you up for fewer calories" in text


def test_mostly_orange_over_budget_has_both_messages() -> None:
    text = feedback.log_speech(entry("fries", 700), status(-300, orange=700))
    assert "300 kilocalories over today" in text
    assert "green-heavy" in text


def test_no_orange_hint_below_half() -> None:
    text = feedback.log_speech(entry("pasta", 500), status(500, green=500, orange=400))
    assert "green-heavy" not in text


def test_status_speech_is_what_is_left() -> None:
    assert feedback.status_speech(status(780, green=600, yellow=400)) == "780 kilocalories left today."
    assert feedback.status_speech(status(2200)) == "2,200 kilocalories left today."


def test_status_speech_over_budget() -> None:
    text = feedback.status_speech(status(-250, green=1500, yellow=1000))
    assert text == "You're 250 kilocalories over today."


def test_status_speech_has_no_eaten_range_budget_target_or_water_line() -> None:
    st = {**status(780, green=600, bonus=150, reached=True), "water_ml": 1500}
    assert feedback.status_speech(st) == "780 kilocalories left today."


def test_status_speech_mentions_top_suggestion() -> None:
    sug = [{"food": "porridge", "typical_amount": 1, "typical_unit": "bowl", "typical_kcal": 350, "color": "green"}]
    text = feedback.status_speech(status(780, green=600, suggestions=sug))
    assert text == "780 kilocalories left today. An idea that fits: porridge (about 350 kilocalories)."


def test_status_speech_prefers_the_activity_hint_to_a_suggestion() -> None:
    sug = [{"food": "porridge", "typical_amount": 1, "typical_unit": "bowl", "typical_kcal": 350, "color": "green"}]
    hint = {"kind": "overshoot", "excess": 100, "active_kcal_needed": 200, "walk_minutes": 45, "bike_minutes": 25}
    text = feedback.status_speech({**status(-100, green=600, suggestions=sug), "activity_hint": hint})
    assert text == (
        "You're 100 kilocalories over today. "
        "You're 100 kilocalories over your range. That's about a 45-minute walk or a 25-minute bike ride."
    )
    assert "porridge" not in text
    assert feedback.status_speech({**status(-100), "activity_hint": hint}, tomorrow=True).endswith(
        "bike ride tomorrow morning."
    )


def test_status_speech_without_suggestions_has_no_idea_sentence() -> None:
    assert "fits" not in feedback.status_speech(status(780, green=600))


def _words_banned(text: str) -> list[str]:
    return [w for w in BANNED if re.search(rf"\b{re.escape(w)}\b", text, re.IGNORECASE)]


def test_templates_contain_no_banned_words() -> None:
    assert feedback.TEMPLATES
    for name, template in feedback.TEMPLATES.items():
        assert _words_banned(template) == [], name


@pytest.mark.parametrize("remaining", [800, 200, 0, -400])
@pytest.mark.parametrize("orange", [0, 900])
@pytest.mark.parametrize("bonus", [0, 150])
@pytest.mark.parametrize("reached", [False, True])
def test_rendered_texts_contain_no_banned_words(remaining: int, orange: int, bonus: int, reached: bool) -> None:
    st = status(remaining, green=200, orange=orange, bonus=bonus, reached=reached, suggestions=[{"food": "apple", "typical_kcal": 80}])
    for text in (feedback.log_speech(entry("apple", 80), st), feedback.status_speech(st)):
        assert _words_banned(text) == [], text


def _green_lines() -> list[str]:
    return [feedback.TEMPLATES[key] for key in feedback.GREEN_KEYS]


def test_green_entry_gets_one_encouraging_line_after_the_kcal_left() -> None:
    text = feedback.log_speech(entry("salad", 200, "green"), status(800, green=200))
    core = "Logged: salad, 200 kilocalories. 800 kilocalories left today."
    assert text.startswith(core + " ")
    assert [line for line in _green_lines() if line in text] == [text[len(core) + 1 :]]


def test_green_line_is_stable_per_entry_id_and_varies_across_ids() -> None:
    def line(id: str) -> str:
        return feedback.log_speech(entry("salad", 200, "green", id), status(800, green=200))

    assert line("abc") == line("abc")
    assert len({line(f"id-{n}") for n in range(60)}) == len(feedback.GREEN_KEYS) == 5


def test_yellow_entry_has_no_extra_line() -> None:
    text = feedback.log_speech(entry("pasta", 400, "yellow"), status(800, yellow=400))
    assert text == "Logged: pasta, 400 kilocalories. 800 kilocalories left today."


def test_green_entry_on_an_orange_heavy_day_gets_no_generic_hint() -> None:
    text = feedback.log_speech(entry("salad", 100, "green"), status(500, green=100, orange=700))
    assert "green-heavy" not in text
    assert any(line in text for line in _green_lines())


def test_orange_entry_with_a_habit_swap() -> None:
    swap = {"food": "lentil soup", "typical_kcal": 320}
    text = feedback.log_speech(entry("fries", 700, "orange"), status(500, green=100, orange=700), swap)
    core = "Logged: fries, 700 kilocalories. 500 kilocalories left today."
    assert text == core + " Next time, lentil soup (about 320 kilocalories) is a lighter swap you already like."


def test_orange_entry_with_an_ai_swap() -> None:
    text = feedback.log_speech(
        entry("fries", 700, "orange"), status(500, orange=700), {"text": "oven-baked potato wedges"}
    )
    assert text.endswith(" A lighter swap next time: oven-baked potato wedges.")
    assert "green-heavy" not in text


def test_swap_line_replaces_the_generic_hint_also_when_over_budget() -> None:
    text = feedback.log_speech(
        entry("fries", 700, "orange"), status(-300, orange=700), {"text": "baked wedges"}
    )
    assert "300 kilocalories over today" in text and "lighter swap" in text
    assert "green-heavy" not in text


def test_orange_entry_without_swap_keeps_the_generic_hint() -> None:
    text = feedback.log_speech(entry("fries", 700, "orange"), status(500, orange=700))
    assert text.endswith("A green-heavy next meal fills you up for fewer calories.")


def test_orange_entry_on_a_green_day_without_swap_has_no_extra_line() -> None:
    text = feedback.log_speech(entry("cake", 300, "orange"), status(800, green=900, orange=300))
    assert text == "Logged: cake, 300 kilocalories. 800 kilocalories left today."


def test_order_is_colour_line_then_activity_hint_then_nudge() -> None:
    hint = {"kind": "overshoot", "excess": 100, "active_kcal_needed": 200, "walk_minutes": 45, "bike_minutes": 25}
    text = feedback.log_speech(
        entry("fries", 700, "orange"), status(-100, orange=700), {"text": "baked wedges"}, "Have a drink.", hint
    )
    assert text == (
        "Logged: fries, 700 kilocalories. You're 100 kilocalories over today. "
        "A lighter swap next time: baked wedges. "
        "You're 100 kilocalories over your range. That's about a 45-minute walk or a 25-minute bike ride. "
        "Have a drink."
    )


@pytest.mark.parametrize("swap", [None, {"food": "lentil soup", "typical_kcal": 320}, {"text": "baked wedges"}])
@pytest.mark.parametrize("color", ["green", "yellow", "orange"])
@pytest.mark.parametrize("id", [f"id-{n}" for n in range(6)])
def test_rendered_feedback_lines_contain_no_banned_words(swap, color, id) -> None:
    text = feedback.log_speech(entry("x", 300, color, id), status(500, green=100, orange=300), swap)
    assert _words_banned(text) == [], text


def test_log_speech_states_only_what_is_left_or_over() -> None:
    left = feedback.log_speech(entry("tea", 20), status(500, yellow=20))
    over = feedback.log_speech(entry("tea", 20), status(-400, yellow=1000))
    assert left == "Logged: tea, 20 kilocalories. 500 kilocalories left today."
    assert over == "Logged: tea, 20 kilocalories. You're 400 kilocalories over today."
    for word in ("below", "under", "eat more", "should", "need to"):
        assert word not in left.lower()


SUGGESTION = [{"food": "porridge", "typical_amount": 1, "typical_unit": "bowl", "typical_kcal": 350, "color": "green"}]


def test_status_speech_on_a_fast_day_is_one_sentence() -> None:
    assert feedback.status_speech(status(1900, fast=True)) == "Today is your fasting day."
    assert feedback.status_speech(status(1900, yellow=300, fast=True)) == "Today is your fasting day."
    text = feedback.status_speech(status(1500, orange=400, bonus=200, suggestions=SUGGESTION, reached=True, fast=True))
    assert text == "Today is your fasting day."


def test_log_speech_on_a_fast_day_has_no_left_line() -> None:
    text = feedback.log_speech(entry("tea", 20, "yellow"), status(1900, yellow=20, fast=True))
    assert text == "Logged: tea, 20 kilocalories."


def test_log_speech_on_a_fast_day_keeps_the_green_and_swap_lines() -> None:
    green = feedback.log_speech(entry("salad", 100, "green"), status(1900, green=100, fast=True))
    assert green.startswith("Logged: salad, 100 kilocalories. ") and "left" not in green
    swap = feedback.log_speech(
        entry("fries", 700, "orange"), status(1900, orange=700, fast=True), {"text": "baked wedges"}
    )
    assert swap == "Logged: fries, 700 kilocalories. A lighter swap next time: baked wedges."


def test_log_speech_on_a_fast_day_has_no_generic_orange_hint() -> None:
    text = feedback.log_speech(entry("fries", 700, "orange"), status(1900, orange=700, fast=True))
    assert text == "Logged: fries, 700 kilocalories."


@pytest.mark.parametrize("color", ["green", "yellow", "orange"])
@pytest.mark.parametrize("eaten", [0, 300])
def test_fast_day_feedback_contains_no_banned_words(color: str, eaten: int) -> None:
    st = status(1900, **{color: eaten}, fast=True)
    for text in (
        feedback.log_speech(entry("x", max(eaten, 1), color, "id-1"), st, {"text": "baked wedges"}),
        feedback.status_speech(st),
    ):
        assert _words_banned(text) == [], text
