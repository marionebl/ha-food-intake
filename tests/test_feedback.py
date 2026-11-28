"""Tests for the feedback texts."""

from __future__ import annotations

import re

import pytest

from custom_components.food_intake import feedback

BANNED = ["bad", "fail", "cheat", "guilty", "too much", "warning", "naughty", "sin", "forbidden", "junk", "overate", "binge"]


def status(remaining: int, *, green=0, yellow=0, orange=0, suggestions=None, bonus=0, reached=False) -> dict:
    eaten = green + yellow + orange
    return {
        "budget": eaten + remaining,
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
    assert text == "Logged: lentil curry, 520 kcal. You have 780 kcal left today."


def test_log_over_budget() -> None:
    text = feedback.log_speech(entry("pizza", 900), status(-250, green=1500, orange=900))
    assert text == (
        "Logged: pizza, 900 kcal. You're 250 kcal above today's budget. "
        "One day is just one data point; your trend counts."
    )


def test_log_on_budget_counts_as_left() -> None:
    text = feedback.log_speech(entry("soup", 300), status(0, green=300))
    assert "0 kcal left today" in text


def test_mostly_orange_day_mentions_green_heavy_next_meal() -> None:
    text = feedback.log_speech(entry("fries", 700), status(500, green=100, orange=700))
    assert "green-heavy next meal fills you up for fewer calories" in text


def test_mostly_orange_over_budget_has_both_messages() -> None:
    text = feedback.log_speech(entry("fries", 700), status(-100, orange=700))
    assert "above today's budget" in text
    assert "green-heavy" in text


def test_no_orange_hint_below_half() -> None:
    text = feedback.log_speech(entry("pasta", 500), status(500, green=500, orange=400))
    assert "green-heavy" not in text


def test_status_speech_under_budget() -> None:
    text = feedback.status_speech(status(780, green=600, yellow=400))
    assert text == "You've had 1000 kcal so far and have 780 kcal left today."


def test_status_speech_over_budget() -> None:
    text = feedback.status_speech(status(-250, green=1500, yellow=1000))
    assert text.startswith("You've had 2500 kcal so far and you're 250 kcal above today's budget.")
    assert "your trend counts" in text


def test_status_speech_nothing_logged() -> None:
    assert feedback.status_speech(status(2200)) == "Nothing logged yet today. Your budget is 2200 kcal."


def test_status_speech_names_the_activity_bonus() -> None:
    text = feedback.status_speech(status(780, green=600, bonus=150))
    assert text == (
        "You've had 600 kcal so far and have 780 kcal left today. "
        "Your budget today is 1380 kcal, including 150 kcal from your activity."
    )


def test_status_speech_nothing_logged_with_bonus() -> None:
    text = feedback.status_speech(status(2000, bonus=100))
    assert text == (
        "Nothing logged yet today. "
        "Your budget today is 2000 kcal, including 100 kcal from your activity."
    )


def test_no_activity_sentence_without_bonus() -> None:
    assert "activity" not in feedback.status_speech(status(780, green=600, bonus=0))
    assert "activity" not in feedback.status_speech(status(2200))


def test_status_speech_over_budget_with_bonus() -> None:
    text = feedback.status_speech(status(-100, green=1500, yellow=600, bonus=200))
    assert "100 kcal above today's budget" in text
    assert "including 200 kcal from your activity" in text


def test_status_speech_notes_a_reached_target() -> None:
    text = feedback.status_speech(status(780, green=600, reached=True))
    assert text.endswith("You're at your target weight; the budget now keeps it steady.")
    assert text.count("target weight") == 1


def test_status_speech_nothing_logged_with_reached_target() -> None:
    text = feedback.status_speech(status(1900, reached=True))
    assert text == (
        "Nothing logged yet today. Your budget is 1900 kcal. "
        "You're at your target weight; the budget now keeps it steady."
    )


def test_no_target_line_before_the_target() -> None:
    assert "target" not in feedback.status_speech(status(780, green=600))


def test_status_speech_mentions_top_suggestion() -> None:
    sug = [{"food": "porridge", "typical_amount": 1, "typical_unit": "bowl", "typical_kcal": 350, "color": "green"}]
    text = feedback.status_speech(status(780, green=600, suggestions=sug))
    assert "porridge (about 350 kcal)" in text


def test_status_speech_without_suggestions_has_no_idea_sentence() -> None:
    assert "fits" not in feedback.status_speech(status(780, green=600))


def _words_banned(text: str) -> list[str]:
    return [w for w in BANNED if re.search(rf"\b{re.escape(w)}\b", text, re.IGNORECASE)]


def test_templates_contain_no_banned_words() -> None:
    assert feedback.TEMPLATES
    for name, template in feedback.TEMPLATES.items():
        assert _words_banned(template) == [], name


@pytest.mark.parametrize("remaining", [800, 0, -400])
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
    core = "Logged: salad, 200 kcal. You have 800 kcal left today."
    assert text.startswith(core + " ")
    assert [line for line in _green_lines() if line in text] == [text[len(core) + 1 :]]


def test_green_line_is_stable_per_entry_id_and_varies_across_ids() -> None:
    def line(id: str) -> str:
        return feedback.log_speech(entry("salad", 200, "green", id), status(800, green=200))

    assert line("abc") == line("abc")
    assert len({line(f"id-{n}") for n in range(60)}) == len(feedback.GREEN_KEYS) == 5


def test_yellow_entry_has_no_extra_line() -> None:
    text = feedback.log_speech(entry("pasta", 400, "yellow"), status(800, yellow=400))
    assert text == "Logged: pasta, 400 kcal. You have 800 kcal left today."


def test_green_entry_on_an_orange_heavy_day_gets_no_generic_hint() -> None:
    text = feedback.log_speech(entry("salad", 100, "green"), status(500, green=100, orange=700))
    assert "green-heavy" not in text
    assert any(line in text for line in _green_lines())


def test_orange_entry_with_a_habit_swap() -> None:
    swap = {"food": "lentil soup", "typical_kcal": 320}
    text = feedback.log_speech(entry("fries", 700, "orange"), status(500, green=100, orange=700), swap)
    core = "Logged: fries, 700 kcal. You have 500 kcal left today."
    assert text == core + " Next time, lentil soup (about 320 kcal) is a lighter swap you already like."


def test_orange_entry_with_an_ai_swap() -> None:
    text = feedback.log_speech(
        entry("fries", 700, "orange"), status(500, orange=700), {"text": "oven-baked potato wedges"}
    )
    assert text.endswith(" A lighter swap next time: oven-baked potato wedges.")
    assert "green-heavy" not in text


def test_swap_line_replaces_the_generic_hint_also_when_over_budget() -> None:
    text = feedback.log_speech(
        entry("fries", 700, "orange"), status(-100, orange=700), {"text": "baked wedges"}
    )
    assert "above today's budget" in text and "lighter swap" in text
    assert "green-heavy" not in text


def test_orange_entry_without_swap_keeps_the_generic_hint() -> None:
    text = feedback.log_speech(entry("fries", 700, "orange"), status(500, orange=700))
    assert text.endswith("A green-heavy next meal fills you up for fewer calories.")


def test_orange_entry_on_a_green_day_without_swap_has_no_extra_line() -> None:
    text = feedback.log_speech(entry("cake", 300, "orange"), status(800, green=900, orange=300))
    assert text == "Logged: cake, 300 kcal. You have 800 kcal left today."


@pytest.mark.parametrize("swap", [None, {"food": "lentil soup", "typical_kcal": 320}, {"text": "baked wedges"}])
@pytest.mark.parametrize("color", ["green", "yellow", "orange"])
@pytest.mark.parametrize("id", [f"id-{n}" for n in range(6)])
def test_rendered_feedback_lines_contain_no_banned_words(swap, color, id) -> None:
    text = feedback.log_speech(entry("x", 300, color, id), status(500, green=100, orange=300), swap)
    assert _words_banned(text) == [], text
