"""Tests for the evening snack idea."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .conftest import FakeAI, call, local

pytestmark = pytest.mark.usefixtures("setup")

EVENING = "2026-11-28 20:00:00+01:00"  # a Saturday; the range is 1650 to 2000 without activity
TODAY = "2026-11-28"
@pytest.fixture(autouse=True)
def no_meal_ideas(monkeypatch: pytest.MonkeyPatch) -> None:
    """The dinner window overlaps the snack window; these tests are about the snack alone (see test_meal_ideas)."""
    monkeypatch.setattr("custom_components.food_intake.mealideas.meal_at", lambda now: "snack")


def idea(**extra: Any) -> dict[str, Any]:
    return {"items": "250 g edamame; 2 slices of bread with feta", "total_kcal": 620, "total_protein_g": 38, **extra}


stock_requests: list[ServiceCall] = []


@pytest.fixture
def stock(hass: HomeAssistant) -> list[dict[str, Any]]:
    """The open items of todo.vorrat; the todo.get_items service answers from this list."""
    items: list[dict[str, Any]] = [
        {"summary": "Edamame", "description": "500 g", "status": "needs_action", "uid": "1"},
        {"summary": "Toastbrot", "description": "1 Packung", "status": "needs_action", "uid": "2", "due": "2026-12-01"},
        {"summary": "Feta", "description": "200 g", "status": "needs_action", "uid": "3", "due": TODAY},
    ]
    stock_requests.clear()

    async def get_items(call_: ServiceCall) -> dict[str, Any]:
        stock_requests.append(call_)
        return {"todo.vorrat": {"items": list(items)}}

    hass.services.async_register("todo", "get_items", get_items, supports_response=SupportsResponse.ONLY)
    return items


async def entries_below(hass: HomeAssistant, kcal: int) -> None:
    """Log what has been eaten so far, at noon."""
    await call(hass, "log", food="lunch", kcal=kcal, color="yellow", when=local(2026, 11, 28, 12, 0).isoformat())


async def status(hass: HomeAssistant) -> dict[str, Any]:
    return await call(hass, "status")  # type: ignore[return-value]


# --- the trigger ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("moment", "called"),
    [
        ("2026-11-28 12:00", False), ("2026-11-28 18:59", False), ("2026-11-28 19:00", True),
        ("2026-11-28 22:59", True), ("2026-11-28 23:00", False),
    ],
)
async def test_the_window_runs_from_19_00_to_22_59(
    hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any, moment: str, called: bool
) -> None:
    await entries_below(hass, 920)
    freezer.move_to(f"{moment}:00+01:00")
    if called:
        ai.queue(idea())
    result = await status(hass)
    assert len(ai.tasks) == int(called)
    assert ("snack_idea" in result) is called
    if not called:
        assert "snack" not in result["speech"].lower()


@pytest.mark.parametrize(("eaten", "called"), [(1349, True), (1350, True), (1351, False), (1650, False)])
async def test_the_gap_to_the_range_low_must_be_300_or_more(
    hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any, eaten: int, called: bool
) -> None:
    await entries_below(hass, eaten)
    freezer.move_to(EVENING)
    if called:
        ai.queue(idea())
    await status(hass)
    assert len(ai.tasks) == int(called)


async def test_a_fast_day_has_no_snack_idea(hass: HomeAssistant, ai: FakeAI, stock: list, setup: Any, freezer: Any) -> None:
    hass.config_entries.async_update_entry(setup, options={"fast_weekdays": ["sat"], "fast_start": "2026-11-01"})
    await hass.async_block_till_done()
    freezer.move_to(EVENING)
    result = await status(hass)
    assert result["fast_day"] is True and ai.tasks == [] and "snack_idea" not in result


async def test_a_past_day_has_no_snack_idea(hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any) -> None:
    freezer.move_to(EVENING)
    result = await call(hass, "status", date="2026-11-27")
    assert ai.tasks == [] and "snack_idea" not in result


async def test_nothing_in_stock_means_no_ai_call_and_no_idea(hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any) -> None:
    stock.clear()
    await entries_below(hass, 920)
    freezer.move_to(EVENING)
    result = await status(hass)
    assert ai.tasks == [] and "snack_idea" not in result


async def test_sensors_never_trigger_the_ai(hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any, setup: Any) -> None:
    await entries_below(hass, 920)
    freezer.move_to(EVENING)
    await setup.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert ai.tasks == []


# --- the idea ----------------------------------------------------------------------------------------------------------


async def test_the_status_speech_and_response_have_the_idea(hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any) -> None:
    await entries_below(hass, 920)
    freezer.move_to(EVENING)
    ai.queue(idea())
    result = await status(hass)
    assert result["speech"].startswith("980 kilocalories left today. ")
    assert result["speech"].endswith(
        "You're 730 kilocalories under your range. A snack idea: 250 grams of edamame and "
        "2 slices of bread with feta, about 620 kilocalories."
    )
    snack = result["snack_idea"]
    assert snack["items"] == [{"name": "250 g edamame"}, {"name": "2 slices of bread with feta"}]
    assert (snack["total_kcal"], snack["total_protein_g"], snack["gap"]) == (620, 38, 730)


async def test_the_speech_spells_out_units(hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any) -> None:
    await entries_below(hass, 920)
    freezer.move_to(EVENING)
    ai.queue({"items": "1 kg skyr 0.2%; 30 g nuts/seeds; 1 l oat drink", "total_kcal": 1, "total_protein_g": 1})
    speech = (await status(hass))["speech"]
    assert "1 kilogram of skyr 0.2 percent, 30 grams of nuts seeds and 1 litre of oat drink, about 1 kilocalorie." in speech


async def test_the_prompt_has_what_the_ai_needs(hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any) -> None:
    for day in (26, 27):
        await call(hass, "log", food="porridge", kcal=350, color="yellow", when=local(2026, 11, day, 8, 0).isoformat())
    await entries_below(hass, 920)
    freezer.move_to(EVENING)
    ai.queue(idea())
    await status(hass)
    task = ai.tasks[0]
    text = task.instructions
    assert "Edamame: 500 g" in text and "Toastbrot: 1 Packung (due 2026-12-01)" in text and "Feta: 200 g (due 2026-11-28)" in text
    assert "730 kcal to the bottom of the range" in text and "about 905 kcal to the middle" in text
    assert "12:00 lunch 920 kcal" in text
    assert "porridge" in text.lower()
    for rule in ("quick", "no cooking beyond heating", "protein", "only items from the list", "name amounts"):
        assert rule in text
    assert ai.fields(task) == {"items", "total_kcal", "total_protein_g"}
    assert "separated by semicolons" in text
    request = stock_requests[0]
    assert request.data["entity_id"] == "todo.vorrat" and request.data["status"] == ["needs_action"]


async def test_the_prompt_prefers_lean_protein(hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any) -> None:
    await entries_below(hass, 920)
    freezer.move_to(EVENING)
    ai.queue(idea())
    await status(hass)
    text = ai.tasks[0].instructions
    for word in ("lean", "skyr", "quark", "egg whites", "edamame", "chickpeas", "lentils", "chicken", "fish", "cottage cheese", "tofu", "15 g", "garnish", "full-fat cheese", "nuts", "seeds", "no lean source"):
        assert word in text, word


async def test_expired_items_are_not_in_the_prompt_and_the_list_is_capped(hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any) -> None:
    stock.append({"summary": "Joghurt", "description": "1 Becher", "status": "needs_action", "uid": "9", "due": "2026-11-27"})
    stock.extend({"summary": f"Item{n:03d}", "description": "1", "status": "needs_action", "uid": f"x{n}"} for n in range(80))
    await entries_below(hass, 920)
    freezer.move_to(EVENING)
    ai.queue(idea())
    await status(hass)
    text = ai.tasks[0].instructions
    assert "Joghurt" not in text
    assert len([l for l in text.splitlines() if l.startswith("- ") and ("Item" in l or "Edamame" in l or "Toast" in l or "Feta" in l)]) == 60


# --- the cache ----------------------------------------------------------------------------------------------------------


async def test_one_ai_call_per_cache_period(hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any) -> None:
    await entries_below(hass, 920)
    freezer.move_to(EVENING)
    ai.queue(idea())
    first = await status(hass)
    second = await status(hass)
    again = await call(hass, "suggest_snack")
    assert len(ai.tasks) == 1
    assert second["snack_idea"] == first["snack_idea"] and again["snack_idea"] == first["snack_idea"]
    freezer.tick(timedelta(minutes=59))
    await status(hass)
    assert len(ai.tasks) == 1
    freezer.tick(timedelta(minutes=2))
    ai.queue(idea(total_kcal=500))
    assert (await status(hass))["snack_idea"]["total_kcal"] == 500
    assert len(ai.tasks) == 2


async def test_a_new_entry_invalidates_the_cache(hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any) -> None:
    await entries_below(hass, 920)
    freezer.move_to(EVENING)
    ai.queue(idea(), idea(total_kcal=400))
    await status(hass)
    resp = await call(hass, "log", food="apple", kcal=80, color="green")
    assert len(ai.tasks) == 2  # the log reply asked again: the gap is still 650
    assert "You're 650 kilocalories under your range. A snack idea:" in resp["speech"]
    assert resp["speech"].endswith("about 400 kilocalories.")
    await status(hass)
    assert len(ai.tasks) == 2


async def test_an_edited_entry_invalidates_the_cache(hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any) -> None:
    await entries_below(hass, 920)
    entry = (await call(hass, "status"))["entries"][0]
    freezer.move_to(EVENING)
    ai.queue(idea(), idea(total_kcal=300))
    await status(hass)
    await call(hass, "update_entry", entry_id=entry["id"], kcal=800)
    assert (await status(hass))["snack_idea"]["total_kcal"] == 300


# --- log replies ----------------------------------------------------------------------------------------------------------


async def test_a_log_reply_in_the_window_appends_the_idea_while_the_gap_is_large(hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any) -> None:
    freezer.move_to(EVENING)
    ai.queue(idea())
    resp = await call(hass, "log", food="apple", kcal=80, color="green")
    assert len(ai.tasks) == 1
    assert resp["speech"].endswith(
        "You're 1,570 kilocalories under your range. A snack idea: 250 grams of edamame and "
        "2 slices of bread with feta, about 620 kilocalories."
    )
    assert resp["today"]["snack_idea"]["gap"] == 1570


async def test_a_log_reply_has_no_idea_once_the_gap_is_below_300(hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any) -> None:
    await entries_below(hass, 1000)
    freezer.move_to(EVENING)
    resp = await call(hass, "log", food="cake", kcal=400, color="orange")  # the gap is now 250
    assert ai.tasks == [] and "snack" not in resp["speech"].lower()


async def test_a_drink_gets_no_snack_line(hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any) -> None:
    freezer.move_to(EVENING)
    resp = await call(hass, "log", food="water", amount=250, unit="ml")
    assert ai.tasks == [] and "snack" not in resp["speech"].lower()


async def test_a_log_reply_outside_the_window_has_no_idea(hass: HomeAssistant, ai: FakeAI, stock: list) -> None:
    resp = await call(hass, "log", food="apple", kcal=80, color="green")
    assert ai.tasks == [] and "snack" not in resp["speech"].lower()


async def test_an_ai_failure_does_not_break_status_or_logging(hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any) -> None:
    await entries_below(hass, 920)
    freezer.move_to(EVENING)
    ai.queue(HomeAssistantError("boom"), HomeAssistantError("boom"))
    result = await status(hass)
    assert "snack_idea" not in result and result["speech"].startswith("980 kilocalories left today.")
    resp = await call(hass, "log", food="apple", kcal=80, color="green")
    assert resp["speech"].startswith("Logged: apple")


# --- the service and the context -------------------------------------------------------------------------------------------------


async def test_the_service_works_at_any_time_but_only_below_the_range(hass: HomeAssistant, ai: FakeAI, stock: list) -> None:
    await entries_below(hass, 920)
    ai.queue(idea())
    result = await call(hass, "suggest_snack")
    assert result["snack_idea"]["gap"] == 730 and result["speech"].startswith("You're 730 kilocalories under your range.")
    await entries_below(hass, 800)  # now 1720 eaten: inside the range
    again = await call(hass, "suggest_snack")
    assert again["snack_idea"] is None and len(ai.tasks) == 1


async def test_the_context_has_the_cached_idea(hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any) -> None:
    await entries_below(hass, 920)
    freezer.move_to(EVENING)
    await hass.async_block_till_done()
    assert "Snack idea" not in hass.states.get("sensor.food_intake_context").attributes["text"]
    ai.queue(idea())
    await status(hass)
    await hass.async_block_till_done()
    text = hass.states.get("sensor.food_intake_context").attributes["text"]
    assert "Snack idea: 250 g edamame and 2 slices of bread with feta, about 620 kcal." in text
    assert dt_util.now().hour == 20


async def test_a_slow_snack_call_does_not_block_the_status(
    hass: HomeAssistant, ai: FakeAI, stock: list, freezer: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def slow(*args: Any, **kwargs: Any) -> dict[str, Any]:
        freezer.tick(timedelta(seconds=30))  # the test clock is frozen: let the time pass for the timeout
        await asyncio.sleep(30)
        return {}

    monkeypatch.setattr("custom_components.food_intake.manager.SNACK_TIMEOUT", 0.05)
    monkeypatch.setattr("custom_components.food_intake.ai.AIClient.async_suggest_snack", slow)
    await entries_below(hass, 920)
    freezer.move_to(EVENING)
    result = await status(hass)
    assert "snack_idea" not in result and result["speech"] == "980 kilocalories left today."
    assert "No snack idea" in caplog.text
    resp = await call(hass, "log", food="apple", kcal=80, color="green")  # the log reply is not blocked either
    assert resp["speech"].startswith("Logged: apple") and "snack" not in resp["speech"].lower()
    with pytest.raises(HomeAssistantError):
        await call(hass, "suggest_snack")  # asked for explicitly, it says so
