"""Tests for food_intake.log_weight."""

from __future__ import annotations

from datetime import timedelta
import re
from typing import Any

import probatio
import pytest

from homeassistant.core import HomeAssistant

from .conftest import FakeAI, call, local
from .test_status import _steady_weights

pytestmark = pytest.mark.usefixtures("setup")

SHORTHAND = re.compile(r"\b(kcal|kg|g|ml|l)\b|[%/]")


async def weigh(hass: HomeAssistant, **data: Any) -> dict[str, Any]:
    return await call(hass, "log_weight", **data)  # type: ignore[return-value]


async def test_a_weight_is_logged_with_a_record_and_speech(hass: HomeAssistant) -> None:
    resp = await weigh(hass, kg=85.4)

    weight = resp["weight"]
    assert set(weight) == {"id", "ts", "kg", "source", "health_synced"}
    assert weight["kg"] == 85.4
    assert weight["source"] == "manual"
    assert weight["health_synced"] is False
    assert weight["ts"] == "2026-11-28T12:00:00+01:00"
    assert resp["speech"] == "Logged 85.4 kilograms."
    assert set(resp) == {"weight", "speech"}


async def test_ids_are_unique(hass: HomeAssistant) -> None:
    assert (await weigh(hass, kg=85))["weight"]["id"] != (await weigh(hass, kg=85))["weight"]["id"]


async def test_when_and_source_are_used(hass: HomeAssistant) -> None:
    weight = (await weigh(hass, kg=85.4, when=local(2026, 11, 27, 6, 45).isoformat(), source="voice"))["weight"]
    assert weight["ts"] == "2026-11-27T06:45:00+01:00"
    assert weight["source"] == "voice"


@pytest.mark.parametrize("source", ["voice", "claude", "photo", "manual", "shortcut", "dashboard"])
async def test_every_source_of_log_is_accepted(hass: HomeAssistant, source: str) -> None:
    assert (await weigh(hass, kg=85, source=source))["weight"]["source"] == source


@pytest.mark.parametrize("data", [{"kg": 19.9}, {"kg": 300.1}, {"kg": "abc"}, {}, {"kg": 85, "source": "bogus"}])
async def test_bad_input_is_rejected(hass: HomeAssistant, data: dict[str, Any]) -> None:
    with pytest.raises(probatio.Invalid):
        await weigh(hass, **data)


@pytest.mark.parametrize(("kg", "expected"), [(20, 20.0), (300, 300.0), ("85.44", 85.4), (85.46, 85.5)])
async def test_the_value_is_kept_with_one_decimal(hass: HomeAssistant, kg: Any, expected: float) -> None:
    assert (await weigh(hass, kg=kg))["weight"]["kg"] == expected


async def test_the_trend_is_added_when_one_exists(hass: HomeAssistant, weights: list) -> None:
    _steady_weights(weights, days=29, kg=80.0)

    resp = await weigh(hass, kg=85.4)

    assert resp["speech"] == "Logged 85.4 kilograms. Your trend weight is 80.0 kilograms."
    assert not SHORTHAND.search(resp["speech"])


async def test_the_trend_comes_from_the_health_sensor_only(hass: HomeAssistant, weights: list) -> None:
    await weigh(hass, kg=100)
    assert (await call(hass, "status"))["trend_weight"] is None

    _steady_weights(weights, days=29, kg=80.0)
    await weigh(hass, kg=100)
    assert (await call(hass, "status"))["trend_weight"] == 80.0


async def test_logging_a_weight_asks_no_ai_and_logs_no_food(hass: HomeAssistant, ai: FakeAI) -> None:
    await weigh(hass, kg=85.4)
    assert ai.tasks == []
    assert (await call(hass, "list_entries"))["entries"] == []


async def test_weights_are_persisted(hass: HomeAssistant, hass_storage: dict) -> None:
    weight = (await weigh(hass, kg=85.4))["weight"]
    assert hass_storage["food_intake"]["data"]["weights"] == [weight]


async def test_weights_are_loaded_again(hass: HomeAssistant, setup: Any) -> None:
    weight = (await weigh(hass, kg=85.4))["weight"]
    store = setup.runtime_data.manager.store
    await store.async_load()
    assert store.weights == [weight]


async def test_stored_weights_are_kept_oldest_first(hass: HomeAssistant, setup: Any) -> None:
    await weigh(hass, kg=86, when=(local(2026, 11, 28, 12) - timedelta(days=1)).isoformat())
    await weigh(hass, kg=85, when=local(2026, 11, 28, 7).isoformat())
    assert [w["kg"] for w in setup.runtime_data.manager.store.weights] == [86, 85]
