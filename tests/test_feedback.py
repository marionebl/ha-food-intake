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
    assert text == "Logged: lentil curry, 520 kilocalories. Room for 530 to 880 kilocalories more today."


def test_log_over_budget() -> None:
    text = feedback.log_speech(entry("pizza", 900), status(-250, green=1500, orange=900))
    assert text == (
        "Logged: pizza, 900 kilocalories. You're 150 kilocalories above your range. "
        "One day is just one data point; your trend counts."
    )


def test_log_inside_the_range() -> None:
    text = feedback.log_speech(entry("soup", 300), status(0, green=300))
    assert text == "Logged: soup, 300 kilocalories. That puts you in your range for today."


def test_mostly_orange_day_mentions_green_heavy_next_meal() -> None:
    text = feedback.log_speech(entry("fries", 700), status(500, green=100, orange=700))
    assert "green-heavy next meal fills you up for fewer calories" in text


def test_mostly_orange_over_budget_has_both_messages() -> None:
    text = feedback.log_speech(entry("fries", 700), status(-300, orange=700))
    assert "200 kilocalories above your range" in text
    assert "green-heavy" in text


def test_no_orange_hint_below_half() -> None:
    text = feedback.log_speech(entry("pasta", 500), status(500, green=500, orange=400))
    assert "green-heavy" not in text


def test_status_speech_under_budget() -> None:
    text = feedback.status_speech(status(780, green=600, yellow=400))
    assert text == "You've had 1000 kilocalories so far. You have room for 530 to 880 kilocalories more today."


def test_status_speech_over_budget() -> None:
    text = feedback.status_speech(status(-250, green=1500, yellow=1000))
    assert text.startswith("You've had 2500 kilocalories so far. You're 150 kilocalories above your range.")
    assert "your trend counts" in text


def test_status_speech_nothing_logged() -> None:
    assert feedback.status_speech(status(2200)) == "Nothing logged yet today. Your budget is 2200 kilocalories."


def test_status_speech_names_the_activity_bonus() -> None:
    text = feedback.status_speech(status(780, green=600, bonus=150))
    assert text == (
        "You've had 600 kilocalories so far. You have room for 530 to 880 kilocalories more today. "
        "Your budget today is 1380 kilocalories, including 150 kilocalories from your activity."
    )


def test_status_speech_nothing_logged_with_bonus() -> None:
    text = feedback.status_speech(status(2000, bonus=100))
    assert text == (
        "Nothing logged yet today. "
        "Your budget today is 2000 kilocalories, including 100 kilocalories from your activity."
    )


def test_no_activity_sentence_without_bonus() -> None:
    assert "activity" not in feedback.status_speech(status(780, green=600, bonus=0))
    assert "activity" not in feedback.status_speech(status(2200))


def test_status_speech_over_budget_with_bonus() -> None:
    text = feedback.status_speech(status(-300, green=1500, yellow=600, bonus=200))
    assert "200 kilocalories above your range" in text
    assert "including 200 kilocalories from your activity" in text


def test_status_speech_notes_a_reached_target() -> None:
    text = feedback.status_speech(status(780, green=600, reached=True))
    assert text.endswith("You're at your target weight; the budget now keeps it steady.")
    assert text.count("target weight") == 1


def test_status_speech_nothing_logged_with_reached_target() -> None:
    text = feedback.status_speech(status(1900, reached=True))
    assert text == (
        "Nothing logged yet today. Your budget is 1900 kilocalories. "
        "You're at your target weight; the budget now keeps it steady."
    )


def test_no_target_line_before_the_target() -> None:
    assert "target" not in feedback.status_speech(status(780, green=600))


def test_status_speech_mentions_top_suggestion() -> None:
    sug = [{"food": "porridge", "typical_amount": 1, "typical_unit": "bowl", "typical_kcal": 350, "color": "green"}]
    text = feedback.status_speech(status(780, green=600, suggestions=sug))
    assert "porridge (about 350 kilocalories)" in text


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
    core = "Logged: salad, 200 kilocalories. Room for 550 to 900 kilocalories more today."
    assert text.startswith(core + " ")
    assert [line for line in _green_lines() if line in text] == [text[len(core) + 1 :]]


def test_green_line_is_stable_per_entry_id_and_varies_across_ids() -> None:
    def line(id: str) -> str:
        return feedback.log_speech(entry("salad", 200, "green", id), status(800, green=200))

    assert line("abc") == line("abc")
    assert len({line(f"id-{n}") for n in range(60)}) == len(feedback.GREEN_KEYS) == 5


def test_yellow_entry_has_no_extra_line() -> None:
    text = feedback.log_speech(entry("pasta", 400, "yellow"), status(800, yellow=400))
    assert text == "Logged: pasta, 400 kilocalories. Room for 550 to 900 kilocalories more today."


def test_green_entry_on_an_orange_heavy_day_gets_no_generic_hint() -> None:
    text = feedback.log_speech(entry("salad", 100, "green"), status(500, green=100, orange=700))
    assert "green-heavy" not in text
    assert any(line in text for line in _green_lines())


def test_orange_entry_with_a_habit_swap() -> None:
    swap = {"food": "lentil soup", "typical_kcal": 320}
    text = feedback.log_speech(entry("fries", 700, "orange"), status(500, green=100, orange=700), swap)
    core = "Logged: fries, 700 kilocalories. Room for 250 to 600 kilocalories more today."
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
    assert "above your range" in text and "lighter swap" in text
    assert "green-heavy" not in text


def test_orange_entry_without_swap_keeps_the_generic_hint() -> None:
    text = feedback.log_speech(entry("fries", 700, "orange"), status(500, orange=700))
    assert text.endswith("A green-heavy next meal fills you up for fewer calories.")


def test_orange_entry_on_a_green_day_without_swap_has_no_extra_line() -> None:
    text = feedback.log_speech(entry("cake", 300, "orange"), status(800, green=900, orange=300))
    assert text == "Logged: cake, 300 kilocalories. Room for 550 to 900 kilocalories more today."


@pytest.mark.parametrize("swap", [None, {"food": "lentil soup", "typical_kcal": 320}, {"text": "baked wedges"}])
@pytest.mark.parametrize("color", ["green", "yellow", "orange"])
@pytest.mark.parametrize("id", [f"id-{n}" for n in range(6)])
def test_rendered_feedback_lines_contain_no_banned_words(swap, color, id) -> None:
    text = feedback.log_speech(entry("x", 300, color, id), status(500, green=100, orange=300), swap)
    assert _words_banned(text) == [], text


def test_log_speech_for_all_three_positions() -> None:
    below = feedback.log_speech(entry("tea", 20), status(500, yellow=20))
    inside = feedback.log_speech(entry("tea", 20), status(0, yellow=1000))
    above = feedback.log_speech(entry("tea", 20), status(-400, yellow=1000))
    assert below == "Logged: tea, 20 kilocalories. Room for 250 to 600 kilocalories more today."
    assert inside == "Logged: tea, 20 kilocalories. That puts you in your range for today."
    assert above == (
        "Logged: tea, 20 kilocalories. You're 300 kilocalories above your range. "
        "One day is just one data point; your trend counts."
    )


def test_log_speech_below_the_range_only_states_the_room() -> None:
    text = feedback.log_speech(entry("tea", 20), status(2000, yellow=20))
    assert text == "Logged: tea, 20 kilocalories. Room for 1750 to 2100 kilocalories more today."
    for word in ("below", "under", "eat more", "should", "need to"):
        assert word not in text.lower()


def test_status_speech_for_all_three_positions() -> None:
    below = feedback.status_speech(status(500, yellow=800))
    inside = feedback.status_speech(status(0, yellow=1000))
    above = feedback.status_speech(status(-400, yellow=1000))
    assert below == "You've had 800 kilocalories so far. You have room for 250 to 600 kilocalories more today."
    assert inside == "You've had 1000 kilocalories so far. You're in your range for today."
    assert above == (
        "You've had 1000 kilocalories so far. You're 300 kilocalories above your range. "
        "One day is just one data point; your trend counts."
    )


def test_range_edges_are_inside_the_range() -> None:
    assert "in your range" in feedback.status_speech(status(250, yellow=1000))  # eaten == low
    assert "in your range" in feedback.status_speech(status(-100, yellow=1000))  # eaten == high
    assert "above your range" in feedback.status_speech(status(-101, yellow=1000))
    assert "room for" in feedback.status_speech(status(251, yellow=1000))


SUGGESTION = [{"food": "porridge", "typical_amount": 1, "typical_unit": "bowl", "typical_kcal": 350, "color": "green"}]


def test_status_speech_on_a_fast_day_without_food() -> None:
    assert feedback.status_speech(status(1900, fast=True)) == "Today is your fasting day."


def test_status_speech_on_a_fast_day_with_food() -> None:
    text = feedback.status_speech(status(1900, yellow=300, fast=True))
    assert text == "Today is your fasting day. You've had 300 kilocalories so far."


def test_fast_day_status_has_no_room_activity_suggestion_or_orange_hint() -> None:
    text = feedback.status_speech(status(1500, orange=400, bonus=200, suggestions=SUGGESTION, fast=True))
    assert text == "Today is your fasting day. You've had 400 kilocalories so far."


def test_fast_day_status_keeps_the_target_line() -> None:
    text = feedback.status_speech(status(1900, reached=True, fast=True))
    assert text == (
        "Today is your fasting day. You're at your target weight; the budget now keeps it steady."
    )


def test_log_speech_on_a_fast_day_has_no_range_line() -> None:
    text = feedback.log_speech(entry("tea", 20, "yellow"), status(1900, yellow=20, fast=True))
    assert text == "Logged: tea, 20 kilocalories."


def test_log_speech_on_a_fast_day_keeps_the_green_and_swap_lines() -> None:
    green = feedback.log_speech(entry("salad", 100, "green"), status(1900, green=100, fast=True))
    assert green.startswith("Logged: salad, 100 kilocalories. ") and "range" not in green and "Room" not in green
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
