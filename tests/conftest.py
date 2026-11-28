"""Fixtures for Food Intake tests."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable, Generator
from datetime import date, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from homeassistant.components.ai_task import (
    AITaskEntity,
    AITaskEntityFeature,
    GenDataTask,
    GenDataTaskResult,
)
from homeassistant.config_entries import ConfigEntry, ConfigFlow
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.food_intake.const import (
    CONF_AI_TASK_ENTITY,
    CONF_GOAL_KG_PER_WEEK,
    CONF_PREPERONI_TOKEN,
    CONF_PREPERONI_URL,
    CONF_ACTIVE_ENERGY_ENTITY,
    CONF_START_BUDGET,
    CONF_TARGET_WEIGHT,
    CONF_WEIGHT_ENTITY,
    DOMAIN,
)

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockModule,
    MockPlatform,
    mock_config_flow,
    mock_integration,
    mock_platform,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

PREPERONI_URL = "https://preperoni.example.com"
RECIPES_URL = f"{PREPERONI_URL}/api/admin/list-recipes"
AI_ENTITY = "ai_task.home_claude_ai_task"
WEIGHT_ENTITY = "sensor.test_weight"
ACTIVE_ENTITY = "sensor.test_active_energy"
NOW = "2026-11-28 12:00:00+01:00"


@pytest.fixture
async def clock(hass: HomeAssistant, freezer: Any) -> Any:
    """Berlin time zone and a fixed "now" (Saturday noon)."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(NOW)
    return freezer


class FakeAIEntity(AITaskEntity):
    """AI task entity that answers from a queue, so tests run the real ai_task service."""

    _attr_has_entity_name = True
    _attr_name = "Home Claude AI task"
    _attr_supported_features = (
        AITaskEntityFeature.GENERATE_DATA | AITaskEntityFeature.SUPPORT_ATTACHMENTS
    )

    def __init__(self, fake: FakeAI) -> None:
        self._fake = fake

    async def _async_generate_data(self, task: GenDataTask, chat_log: Any) -> GenDataTaskResult:
        return GenDataTaskResult(
            conversation_id=chat_log.conversation_id, data=self._fake.answer(task)
        )


class FakeAI:
    """Scripted answers and a record of the tasks the integration sent."""

    def __init__(self) -> None:
        self.tasks: list[GenDataTask] = []
        self._answers: list[dict[str, Any] | Exception] = []

    def queue(self, *answers: dict[str, Any] | Exception) -> None:
        self._answers.extend(answers)

    def answer(self, task: GenDataTask) -> dict[str, Any]:
        self.tasks.append(task)
        assert self._answers, f"unexpected AI task {task.name!r}: {task.instructions}"
        answer = self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    @staticmethod
    def fields(task: GenDataTask) -> set[str]:
        """Names of the structured output fields the integration asked for."""
        return {str(key) for key in task.structure.schema}


class _FlowHandler(ConfigFlow):
    VERSION = 1


@pytest.fixture
async def ai(hass: HomeAssistant, media_dir: Path) -> AsyncGenerator[FakeAI]:
    """Real ai_task component with a fake entity."""
    fake = FakeAI()
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "ai_task", {})
    entry = MockConfigEntry(domain="fake_ai")
    entry.add_to_hass(hass)

    async def setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
        await hass.config_entries.async_forward_entry_setups(entry, ["ai_task"])
        return True

    async def setup_platform(hass: HomeAssistant, entry: ConfigEntry, add: Callable) -> None:
        add([FakeAIEntity(fake)])

    mock_integration(hass, MockModule("fake_ai", async_setup_entry=setup_entry))
    mock_platform(hass, "fake_ai.ai_task", MockPlatform(async_setup_entry=setup_platform))
    mock_platform(hass, "fake_ai.config_flow")
    with mock_config_flow("fake_ai", _FlowHandler):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get(AI_ENTITY)
    yield fake


@pytest.fixture
def media_dir(hass: HomeAssistant, tmp_path: Path) -> Path:
    """A local media directory known to Home Assistant."""
    path = tmp_path / "media"
    path.mkdir()
    hass.config.media_dirs = {"local": str(path)}
    hass.config.allowlist_external_dirs = {str(path)}
    return path


@pytest.fixture
def weights() -> Generator[list[tuple[datetime, float]]]:
    """Weight readings the integration sees instead of the recorder."""
    readings: list[tuple[datetime, float]] = []

    async def read(hass: HomeAssistant, entity_id: str, now: datetime) -> list:
        return list(readings)

    with patch("custom_components.food_intake.manager.async_weight_readings", read):
        yield readings


@pytest.fixture
def active() -> Generator[dict[date, float]]:
    """Active energy per calendar day the integration sees instead of the recorder."""
    values: dict[date, float] = {}

    async def read(hass: HomeAssistant, entity_id: str, now: datetime) -> dict:
        return dict(values)

    with patch("custom_components.food_intake.manager.async_active_energy", read):
        yield values


@pytest.fixture
def config_data() -> dict[str, Any]:
    return {
        CONF_AI_TASK_ENTITY: AI_ENTITY,
        CONF_WEIGHT_ENTITY: WEIGHT_ENTITY,
        CONF_PREPERONI_URL: PREPERONI_URL,
        CONF_PREPERONI_TOKEN: "test-token",
        CONF_ACTIVE_ENERGY_ENTITY: ACTIVE_ENTITY,
        CONF_START_BUDGET: 1900,
        CONF_TARGET_WEIGHT: 70,
        CONF_GOAL_KG_PER_WEEK: -0.25,
    }


@pytest.fixture
def entry(config_data: dict[str, Any]) -> MockConfigEntry:
    return MockConfigEntry(domain=DOMAIN, title="Food Intake", data=config_data)


@pytest.fixture
def recipes(aioclient_mock: AiohttpClientMocker) -> list[dict[str, Any]]:
    """Preperoni recipes served by the mocked API."""
    data = [
        {"id": "r1", "title": "Lentil Curry", "url": "https://x/r1", "tags": [],
         "ingredients": ["red lentils", "coconut milk"], "servings": 4},
        {"id": "r2", "title": "Pumpkin Soup", "url": "https://x/r2", "tags": [],
         "ingredients": ["pumpkin", "cream"], "servings": 2},
    ]
    aioclient_mock.get(RECIPES_URL, json={"recipes": data})
    return data


@pytest.fixture
async def setup(
    recorder_mock: Any,
    enable_custom_integrations: None,
    hass: HomeAssistant,
    ai: FakeAI,
    weights: list,
    active: dict,
    media_dir: Path,
    clock: Any,
    entry: MockConfigEntry,
    recipes: list,
) -> MockConfigEntry:
    """A loaded Food Intake entry with a fake AI, no weights and two recipes.

    recorder_mock must come before anything that creates `hass`.
    """
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def call(hass: HomeAssistant, service: str, **data: Any) -> dict[str, Any] | None:
    """Call a food_intake service and return its response."""
    return await hass.services.async_call(
        DOMAIN, service, data, blocking=True, return_response=True
    )


def local(*args: int) -> datetime:
    return datetime(*args, tzinfo=dt_util.get_default_time_zone())
