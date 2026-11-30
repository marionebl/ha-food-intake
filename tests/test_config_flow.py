"""Tests for the config and options flow."""

from __future__ import annotations

from typing import Any

import probatio
import pytest

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.food_intake.const import DOMAIN

@pytest.fixture(autouse=True)
async def _core(recorder_mock, enable_custom_integrations, hass: HomeAssistant) -> None:
    """Loading the integration sets up its dependencies, which need the core component."""
    assert await async_setup_component(hass, "homeassistant", {})


@pytest.fixture(autouse=True)
def _no_setup():
    """Config flow tests do not need the entry to load."""
    from unittest.mock import patch

    with patch("custom_components.food_intake.async_setup_entry", return_value=True):
        yield


async def start(hass: HomeAssistant) -> dict[str, Any]:
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})


def field_defaults(result: dict[str, Any]) -> dict[str, Any]:
    return {str(k): k.default() for k in result["data_schema"].schema if k.default is not probatio.UNDEFINED}


async def test_form_shows_defaults(hass: HomeAssistant) -> None:
    result = await start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    defaults = field_defaults(result)
    assert defaults["ai_task_entity"] == "ai_task.home_claude_ai_task"
    assert defaults["weight_entity"] == "sensor.marios_iphone_2_weight"
    assert defaults["active_energy_entity"] == "sensor.marios_iphone_2_active_energy"
    assert defaults["target_weight"] == 70
    assert defaults["start_budget"] == 1900
    assert "start_tdee" not in defaults
    assert defaults["goal_kg_per_week"] == -0.5
    assert "preperoni_token" not in {str(k) for k in result["data_schema"].schema}  # the address is an option, the token never


async def test_create_entry_with_defaults(hass: HomeAssistant) -> None:
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], field_defaults(result))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Food Intake"
    assert result["data"]["ai_task_entity"] == "ai_task.home_claude_ai_task"
    assert result["data"]["start_budget"] == 1900
    assert result["data"]["active_energy_entity"] == "sensor.marios_iphone_2_active_energy"
    assert result["data"]["goal_kg_per_week"] == -0.5


async def test_create_entry_with_custom_values(hass: HomeAssistant) -> None:
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**field_defaults(result), "start_budget": 1800, "goal_kg_per_week": -0.5,
         "target_weight": 72.5},
    )
    assert result["data"]["start_budget"] == 1800
    assert result["data"]["target_weight"] == 72.5
    assert result["data"]["goal_kg_per_week"] == -0.5


@pytest.mark.parametrize("goal", [-1.5, 0.6])
async def test_goal_outside_range_is_rejected(hass: HomeAssistant, goal: float) -> None:
    result = await start(hass)
    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {**field_defaults(result), "goal_kg_per_week": goal}
        )


@pytest.mark.parametrize("goal", [-1.0, 0.5])
async def test_goal_range_limits_are_allowed(hass: HomeAssistant, goal: float) -> None:
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**field_defaults(result), "goal_kg_per_week": goal}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_only_one_instance(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN).add_to_hass(hass)
    result = await start(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


async def test_options_flow_edits_the_same_fields(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    assert {str(k) for k in result["data_schema"].schema} == {
        "ai_task_entity", "weight_entity", "active_energy_entity",
        "start_budget", "goal_kg_per_week", "target_weight", "range_below", "range_above",
        "water_goal_ml", "eating_out_per_week", "preperoni_url", "fast_weekdays", "fast_start",
    }
    defaults = field_defaults(result)
    assert defaults["start_budget"] == 1900
    assert defaults["active_energy_entity"] == "sensor.test_active_energy"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**defaults, "start_budget": 1700, "goal_kg_per_week": -0.5}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["start_budget"] == 1700
    assert entry.options["goal_kg_per_week"] == -0.5


async def test_options_reject_goal_outside_range(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {**field_defaults(result), "goal_kg_per_week": 2}
        )


@pytest.mark.parametrize("target", [39.5, 150.5])
async def test_target_weight_outside_range_is_rejected(hass: HomeAssistant, target: float) -> None:
    result = await start(hass)
    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {**field_defaults(result), "target_weight": target}
        )


@pytest.mark.parametrize("target", [40, 150])
async def test_target_weight_range_limits_are_allowed(hass: HomeAssistant, target: float) -> None:
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**field_defaults(result), "target_weight": target}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_options_edit_the_target_weight(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    defaults = field_defaults(result)
    assert defaults["target_weight"] == 70
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**defaults, "target_weight": 68.5}
    )
    assert entry.options["target_weight"] == 68.5


async def test_range_defaults(hass: HomeAssistant) -> None:
    defaults = field_defaults(await start(hass))
    assert (defaults["range_below"], defaults["range_above"]) == (250, 100)


@pytest.mark.parametrize(("below", "above"), [(0, 0), (800, 500)])
async def test_range_limits_are_allowed(hass: HomeAssistant, below: float, above: float) -> None:
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**field_defaults(result), "range_below": below, "range_above": above}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert (result["data"]["range_below"], result["data"]["range_above"]) == (below, above)


@pytest.mark.parametrize(("field", "value"), [("range_below", -1), ("range_below", 801), ("range_above", -1), ("range_above", 501)])
async def test_range_outside_the_limits_is_rejected(hass: HomeAssistant, field: str, value: float) -> None:
    result = await start(hass)
    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {**field_defaults(result), field: value}
        )


async def test_options_flow_edits_the_range(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    defaults = field_defaults(result)
    assert (defaults["range_below"], defaults["range_above"]) == (250, 100)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**defaults, "range_below": 300, "range_above": 150}
    )
    assert (entry.options["range_below"], entry.options["range_above"]) == (300, 150)


async def test_fasting_options_default_to_none(hass: HomeAssistant) -> None:
    defaults = field_defaults(await start(hass))
    assert defaults["fast_weekdays"] == []
    assert "fast_start" not in defaults


async def test_fasting_options_are_accepted(hass: HomeAssistant) -> None:
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**field_defaults(result), "fast_weekdays": ["sun", "wed"], "fast_start": "2026-12-06"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["fast_weekdays"] == ["sun", "wed"]
    assert result["data"]["fast_start"] == "2026-12-06"


@pytest.mark.parametrize("extra", [{"fast_weekdays": ["funday"]}, {"fast_start": "not a date"}])
async def test_bad_fasting_options_are_rejected(hass: HomeAssistant, extra: dict) -> None:
    result = await start(hass)
    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {**field_defaults(result), **extra}
        )


async def test_options_flow_edits_the_fasting_days(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**field_defaults(result), "fast_weekdays": ["sun"], "fast_start": "2026-12-06"},
    )
    assert entry.options["fast_weekdays"] == ["sun"]
    assert entry.options["fast_start"] == "2026-12-06"


async def test_water_goal_defaults_to_2000(hass: HomeAssistant) -> None:
    assert field_defaults(await start(hass))["water_goal_ml"] == 2000


@pytest.mark.parametrize("goal", [500, 2500, 5000])
async def test_water_goal_limits_are_allowed(hass: HomeAssistant, goal: float) -> None:
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**field_defaults(result), "water_goal_ml": goal}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["water_goal_ml"] == goal


@pytest.mark.parametrize("goal", [400, 5100])
async def test_water_goal_outside_the_limits_is_rejected(hass: HomeAssistant, goal: float) -> None:
    result = await start(hass)
    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {**field_defaults(result), "water_goal_ml": goal}
        )


async def test_eating_out_per_week_defaults_to_1(hass: HomeAssistant) -> None:
    assert field_defaults(await start(hass))["eating_out_per_week"] == 1


@pytest.mark.parametrize("count", [0, 1, 7])
async def test_eating_out_per_week_limits_are_allowed(hass: HomeAssistant, count: float) -> None:
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**field_defaults(result), "eating_out_per_week": count}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["eating_out_per_week"] == count


@pytest.mark.parametrize("count", [-1, 8])
async def test_eating_out_per_week_outside_the_limits_is_rejected(hass: HomeAssistant, count: float) -> None:
    result = await start(hass)
    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {**field_defaults(result), "eating_out_per_week": count}
        )


async def test_preperoni_url_defaults_to_the_deployment(hass: HomeAssistant) -> None:
    assert field_defaults(await start(hass))["preperoni_url"] == "https://preperoni-gamma.vercel.app"


async def test_preperoni_url_is_accepted_and_may_be_blank(hass: HomeAssistant) -> None:
    for value in ("https://example.test", ""):
        result = await start(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**field_defaults(result), "preperoni_url": value}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY and result["data"]["preperoni_url"] == value
        await hass.config_entries.async_remove(result["result"].entry_id)
