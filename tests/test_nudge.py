"""Tests for the drink reminder in the log reply."""

from __future__ import annotations

import aiohttp
import pytest

from homeassistant.core import HomeAssistant

from .conftest import FakeAI, call

pytestmark = pytest.mark.usefixtures("setup")

NO_DRINK = "Nothing to drink logged today yet. A glass of water would go well with this."


def last_drink(at: str) -> str:
    return f"Your last drink was at {at}. A glass of water would go well with this."


async def drink(hass: HomeAssistant, when: str) -> None:
    await call(hass, "log", food="tea", kcal=0, color="green", water_ml=250, when=when)


async def eat(hass: HomeAssistant, **extra) -> dict:
    return await call(hass, "log", food="bread", kcal=200, color="yellow", **extra)


async def test_a_drink_four_hours_ago_is_mentioned_with_its_time(hass: HomeAssistant) -> None:
    await drink(hass, "2026-11-28T08:05:00")
    resp = await eat(hass)
    assert resp["nudge"] == last_drink("08:05")
    assert resp["speech"].endswith(" " + resp["nudge"])


async def test_a_drink_an_hour_ago_means_no_nudge(hass: HomeAssistant) -> None:
    await drink(hass, "2026-11-28T11:00:00")
    resp = await eat(hass)
    assert resp["nudge"] is None
    assert "drink" not in resp["speech"]


async def test_exactly_three_hours_ago_is_due(hass: HomeAssistant) -> None:
    await drink(hass, "2026-11-28T09:00:00")
    assert (await eat(hass))["nudge"] == last_drink("09:00")


async def test_a_drink_yesterday_does_not_count_for_today(hass: HomeAssistant) -> None:
    await drink(hass, "2026-11-27T23:00:00")
    resp = await eat(hass)
    assert resp["nudge"] == NO_DRINK
    assert resp["speech"].endswith(" " + NO_DRINK)


async def test_a_water_entry_gets_no_nudge(hass: HomeAssistant) -> None:
    resp = await call(hass, "log", food="water", amount=250, unit="ml")
    assert resp["nudge"] is None
    resp = await eat(hass, water_ml=100)
    assert resp["nudge"] is None


async def test_backfilling_gets_no_nudge(hass: HomeAssistant) -> None:
    assert (await eat(hass, when="2026-11-28T10:00:00"))["nudge"] is None
    assert (await eat(hass, when="2026-11-28T11:30:00"))["nudge"] == NO_DRINK


async def test_only_drinks_before_the_entry_count(hass: HomeAssistant) -> None:
    await drink(hass, "2026-11-28T11:50:00")
    assert (await eat(hass, when="2026-11-28T11:45:00"))["nudge"] == NO_DRINK


async def test_the_nudge_comes_after_the_colour_line(hass: HomeAssistant) -> None:
    resp = await call(hass, "log", food="salad", kcal=200, color="green")
    green = resp["speech"].removesuffix(" " + NO_DRINK).rsplit(". ", 1)[-1]
    assert resp["speech"].endswith(f"{green} {NO_DRINK}")
    assert resp["speech"].count(NO_DRINK) == 1


async def test_at_03_30_the_previous_tracker_day_counts(hass: HomeAssistant, freezer) -> None:
    await drink(hass, "2026-11-28T23:30:00")
    freezer.move_to("2026-11-29 03:30:00+01:00")
    assert (await eat(hass))["nudge"] == last_drink("23:30")


async def test_after_04_00_the_new_day_starts_without_drinks(hass: HomeAssistant, freezer) -> None:
    await drink(hass, "2026-11-28T23:30:00")
    freezer.move_to("2026-11-29 04:30:00+01:00")
    assert (await eat(hass))["nudge"] == NO_DRINK


async def test_the_photo_service_has_the_nudge(hass: HomeAssistant, ai: FakeAI, media_dir) -> None:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "p.jpg").write_bytes(b"\xff\xd8jpeg")
    ai.queue({"food": "pizza", "kcal_total_plate": 900, "fraction_eaten": 1, "kcal_eaten": 900,
              "color": "orange", "confidence": "high"})
    resp = await call(hass, "log_photo", confirm=True, before="media-source://media_source/local/food_intake/p.jpg")
    assert resp["nudge"] == NO_DRINK
    assert resp["speech"].endswith(NO_DRINK)


async def test_the_photo_endpoint_response_has_the_nudge(hass_client, ai: FakeAI) -> None:
    ai.queue({"food": "pizza", "kcal_total_plate": 900, "fraction_eaten": 1, "kcal_eaten": 900,
              "color": "orange", "confidence": "high"})
    data = aiohttp.FormData()
    data.add_field("confirm", "true")
    data.add_field("photo", b"\xff\xd8x", filename="photo.jpg", content_type="image/jpeg")
    resp = await (await hass_client()).post("/api/food_intake/photo", data=data)
    body = await resp.json()
    assert body["nudge"] == NO_DRINK
    assert body["speech"].endswith(NO_DRINK)
