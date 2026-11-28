"""Tests for the feedback texts."""

from __future__ import annotations

import re

import pytest

from custom_components.kalorien import feedback

BANNED = ["bad", "fail", "cheat", "guilty", "too much", "warning", "naughty", "sin", "forbidden", "junk", "overate", "binge"]


def status(remaining: int, *, green=0, yellow=0, orange=0, suggestions=None) -> dict:
    eaten = green + yellow + orange
    return {
        "budget": eaten + remaining,
        "eaten": eaten,
        "remaining": remaining,
        "colors": {"green": green, "yellow": yellow, "orange": orange},
        "suggestions": suggestions or [],
    }


def entry(food: str, kcal: int) -> dict:
    return {"food": food, "kcal": kcal}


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
def test_rendered_texts_contain_no_banned_words(remaining: int, orange: int) -> None:
    st = status(remaining, green=200, orange=orange, suggestions=[{"food": "apple", "typical_kcal": 80}])
    for text in (feedback.log_speech(entry("apple", 80), st), feedback.status_speech(st)):
        assert _words_banned(text) == [], text
