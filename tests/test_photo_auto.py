"""Tests for the auto and status fields of POST /api/food_intake/photo."""

from __future__ import annotations

from typing import Any

import pytest

from homeassistant.core import HomeAssistant

from .conftest import FakeAI, call
from .test_http import URL, form

pytestmark = pytest.mark.usefixtures("setup", "media_dir")

PHOTO = (b"\xff\xd8photo", "image/jpeg")


def answer(confidence: str | None = "high", scale: str = "", vessel: str = "", kcal: int = 900) -> dict[str, Any]:
    return {
        "food": "pizza", "fraction_eaten": 1.0, "kcal_eaten": kcal, "color": "orange",
        "confidence": confidence, "recipe_match_hint": "", "water_ml": 0, "unit": "plate",
        "scale": scale, "vessel": vessel,
    }


async def post(hass_client, ai: FakeAI, data: dict[str, Any], **fields: str) -> dict[str, Any]:
    ai.queue(data)
    resp = await (await hass_client()).post(URL, data=form(photo=PHOTO, **fields))
    assert resp.status == 200
    return await resp.json()


async def pending_count(hass: HomeAssistant) -> int:
    return len((await call(hass, "status"))["pending"])


async def entry_count(hass: HomeAssistant) -> int:
    return len((await call(hass, "list_entries"))["entries"])


async def test_auto_and_high_logs_at_once(hass: HomeAssistant, hass_client, ai: FakeAI) -> None:
    body = await post(hass_client, ai, answer("high"), confirm="false", auto="true")
    assert body["status"] == "logged"
    assert body["entry"]["food"] == "pizza"
    assert "pending" not in body
    assert (await entry_count(hass), await pending_count(hass)) == (1, 0)


async def test_auto_accepts_yes_and_one_in_any_case(hass: HomeAssistant, hass_client, ai: FakeAI) -> None:
    for value in ("1", "YES"):
        body = await post(hass_client, ai, answer("high"), confirm="false", auto=value)
        assert body["status"] == "logged"


async def test_auto_and_medium_asks_to_confirm(hass: HomeAssistant, hass_client, ai: FakeAI) -> None:
    body = await post(hass_client, ai, answer("medium"), confirm="false", auto="true")
    assert body["status"] == "confirm"
    assert body["pending"]["food"] == "pizza"
    assert body["speech"].endswith("Shall I log it?")
    assert (await entry_count(hass), await pending_count(hass)) == (0, 1)


async def test_auto_and_no_confidence_asks_to_confirm(hass: HomeAssistant, hass_client, ai: FakeAI) -> None:
    body = await post(hass_client, ai, answer(None), confirm="false", auto="true")
    assert body["status"] == "confirm"
    assert (await entry_count(hass), await pending_count(hass)) == (0, 1)


async def test_auto_and_low_asks_what_it_is(hass: HomeAssistant, hass_client, ai: FakeAI) -> None:
    body = await post(hass_client, ai, answer("low", kcal=1200), confirm="false", auto="true")
    assert body["status"] == "ask"
    assert body["speech"] == "I'm not sure what this is. It might be pizza, about 1,200 kilocalories. What is it?"
    assert body["pending"]["food"] == "pizza"
    assert (await entry_count(hass), await pending_count(hass)) == (0, 1)


async def test_auto_and_high_with_an_uncertain_scale_asks_to_confirm(
    hass: HomeAssistant, hass_client, ai: FakeAI
) -> None:
    scale = "food|830|150|520|unsure"
    body = await post(hass_client, ai, answer("high", scale=scale), confirm="false", auto="true")
    assert body["status"] == "confirm"
    assert body["pending"]["scale"]["uncertain"] is True
    assert (await entry_count(hass), await pending_count(hass)) == (0, 1)


async def test_auto_with_an_empty_dish_on_the_scale_saves_nothing(
    hass: HomeAssistant, hass_client, ai: FakeAI
) -> None:
    data = answer("high", scale="empty|520", vessel="new|plate|white plate, blue rim", kcal=0)
    body = await post(hass_client, ai, data, confirm="false", auto="true")
    assert body["status"] == "confirm"
    assert body["pending"]["kind"] == "vessel_weight"
    assert [v["empty_g"] for v in (await call(hass, "list_vessels"))["vessels"]] == [None]  # weight not saved
    assert (await entry_count(hass), await pending_count(hass)) == (0, 1)


async def test_confirm_with_auto_still_keeps_an_empty_dish_pending(
    hass: HomeAssistant, hass_client, ai: FakeAI
) -> None:
    data = answer("high", scale="empty|520", vessel="new|plate|white plate, blue rim", kcal=0)
    body = await post(hass_client, ai, data, confirm="true", auto="true")
    assert body["status"] == "confirm"
    assert [v["empty_g"] for v in (await call(hass, "list_vessels"))["vessels"]] == [None]  # weight not saved


async def test_confirm_with_auto_logs_even_when_low(hass: HomeAssistant, hass_client, ai: FakeAI) -> None:
    body = await post(hass_client, ai, answer("low"), confirm="true", auto="true")
    assert body["status"] == "logged"
    assert await entry_count(hass) == 1


async def test_without_auto_high_is_still_a_proposal(hass: HomeAssistant, hass_client, ai: FakeAI) -> None:
    body = await post(hass_client, ai, answer("high"), confirm="false")
    assert body["status"] == "confirm"
    assert body["speech"].endswith("Shall I log it?")
    assert (await entry_count(hass), await pending_count(hass)) == (0, 1)


async def test_without_auto_confirm_logs_with_status_logged(hass: HomeAssistant, hass_client, ai: FakeAI) -> None:
    body = await post(hass_client, ai, answer("low"), confirm="true")
    assert body["status"] == "logged"
    assert await entry_count(hass) == 1
