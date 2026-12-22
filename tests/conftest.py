"""Fixtures for Food Intake tests."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable, Generator
from datetime import date, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import probatio
import pytest

from homeassistant.components.ai_task import (
    AITaskEntity,
    AITaskEntityFeature,
    GenDataTask,
    GenDataTaskResult,
)
from homeassistant.config_entries import ConfigEntry, ConfigFlow
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

import re

from custom_components.food_intake import feedback
from custom_components.food_intake.manager import FoodIntakeManager
from custom_components.food_intake.const import (
    CONF_AI_TASK_ENTITY,
    CONF_GOAL_KG_PER_WEEK,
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

TODAY_ENTITY = "sensor.preperoni_today"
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
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    """A throwaway config folder, so the photo folder does not land in site-packages."""
    return hass_tmp_config_dir


@pytest.fixture
def photo_dir(hass: HomeAssistant) -> Path:
    """The folder in the config folder where new photos are kept (the backup includes it)."""
    return Path(hass.config.path("food_intake"))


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
        CONF_ACTIVE_ENERGY_ENTITY: ACTIVE_ENTITY,
        CONF_START_BUDGET: 1900,
        CONF_TARGET_WEIGHT: 70,
        CONF_GOAL_KG_PER_WEEK: -0.25,
    }


@pytest.fixture
def entry(config_data: dict[str, Any]) -> MockConfigEntry:
    return MockConfigEntry(domain=DOMAIN, title="Food Intake", data=config_data)


RECIPES = [
    {"id": "r1", "title": "Lentil Curry", "servings": 4,
     "ingredients": ["red lentils", "coconut milk"]},
    {"id": "r2", "title": "Pumpkin Soup", "servings": 2, "ingredients": ["pumpkin", "cream"]},
]


class FakePreperoni:
    """Fake `preperoni` services. The real shapes are not known yet, so tests vary them."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.search_calls: list[dict[str, Any]] = []
        self.get_calls: list[dict[str, Any]] = []
        self.search_shape = "recipes"  # recipes | results | unexpected | error
        self.detail_shape = "recipe"  # recipe | top | unexpected
        self.search_includes_details = False
        self.id_field = "recipe_id"
        self.recipes = [dict(r) for r in RECIPES]
        hass.services.async_register(
            "preperoni", "search", self._search,
            schema=probatio.Schema({probatio.Required("query"): str}),
            supports_response=SupportsResponse.ONLY,
        )
        self.set_id_field("recipe_id")

    def set_id_field(self, field: str) -> None:
        self.id_field = field
        self.hass.services.async_remove("preperoni", "get_recipe")
        self.hass.services.async_register(
            "preperoni", "get_recipe", self._get,
            schema=probatio.Schema({probatio.Required(field): str}),
            supports_response=SupportsResponse.ONLY,
        )

    async def _search(self, call: ServiceCall) -> dict[str, Any]:
        self.search_calls.append(dict(call.data))
        if self.search_shape == "error":
            raise HomeAssistantError("search failed")
        items = [
            r if self.search_includes_details else {"id": r["id"], "title": r["title"]}
            for r in self.recipes
        ]
        if self.search_shape == "unexpected":
            return {"hits": items, "total": len(items)}
        return {self.search_shape: items}

    async def _get(self, call: ServiceCall) -> dict[str, Any]:
        self.get_calls.append(dict(call.data))
        recipe = next(r for r in self.recipes if r["id"] == call.data[self.id_field])
        if self.detail_shape == "unexpected":
            return {"name_only": recipe["title"]}
        return {"recipe": recipe} if self.detail_shape == "recipe" else dict(recipe)


@pytest.fixture
def preperoni(hass: HomeAssistant) -> FakePreperoni:
    """Registered fake preperoni.search and preperoni.get_recipe services."""
    return FakePreperoni(hass)


def set_today(hass: HomeAssistant, state: str = "Lentil Curry", **attributes: Any) -> None:
    """Set sensor.preperoni_today."""
    hass.states.async_set(TODAY_ENTITY, state, attributes)


REAL_RECIPE = {
    "id": "r1", "title": "Linsencurry", "servings": 4, "total_time_min": 35, "tags": ["green", "kids"],
    "photo": "/local/preperoni/img/r1.jpg",
    "ingredients": [
        {"name": "Linsen, rot", "quantity": 200, "unit": "g", "raw": "200 g rote Linsen"},
        {"name": "Kokosmilch", "quantity": 400, "unit": "ml", "raw": ""},
        {"name": "Eier", "quantity": 2, "unit": "none", "raw": ""},
        {"name": "Salz", "quantity": None, "unit": "none", "raw": "Salz"},
    ],
}
PLAN = {
    "exists": True, "rev": 7,
    "data": {
        "weekKey": "2026-48", "recipeIds": ["r1", "r2", "r3"],
        "days": {"r1": "sat", "r2": "sun", "r3": "sun-dessert"}, "status": {"r2": "discarded"}, "cookedAt": {},
    },
}


class FakePlan:
    """The real preperoni.doc_get shape for this week's plan."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.calls: list[str] = []
        self.response: dict[str, Any] = PLAN
        self.by_path: dict[str, Any] = {}  # an answer for one path, e.g. last week's plan
        hass.services.async_register(
            "preperoni", "doc_get", self._get,
            schema=probatio.Schema({probatio.Required("path"): str}), supports_response=SupportsResponse.ONLY,
        )

    async def _get(self, call_: ServiceCall) -> dict[str, Any]:
        self.calls.append(call_.data["path"])
        return self.by_path.get(call_.data["path"], self.response)


@pytest.fixture
def plan(hass: HomeAssistant, preperoni: FakePreperoni) -> FakePlan:
    """Real-shape recipes r1 to r3, the week sensor and a fake doc_get with the plan."""
    preperoni.recipes = [
        {**REAL_RECIPE},
        {**REAL_RECIPE, "id": "r2", "title": "Grießnockerl", "ingredients": [{"name": "Grieß", "quantity": 100, "unit": "g", "raw": "100 g Grieß"}]},
        {**REAL_RECIPE, "id": "r3", "title": "Apfelkuchen", "ingredients": [{"name": "Apfel", "quantity": 3, "unit": "none", "raw": ""}]},
    ]
    hass.states.async_set("sensor.preperoni_week", "2026-48")
    return FakePlan(hass)


class Lists:
    """Fake todo lists; every write is recorded."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.items: dict[str, list[dict[str, Any]]] = {"todo.vorrat": [], "todo.shopping_list": []}
        self.writes: list[str] = []
        self.reads: list[tuple[str, Any]] = []
        hass.services.async_register("todo", "get_items", self._get, supports_response=SupportsResponse.ONLY)
        for name in ("add_item", "update_item", "remove_item", "remove_completed_items"):
            hass.services.async_register("todo", name, self._write(name))

    async def _get(self, call_: ServiceCall) -> dict[str, Any]:
        entity = call_.data["entity_id"]
        self.reads.append((entity, call_.data.get("status")))
        wanted = call_.data.get("status") or ["needs_action", "completed"]
        return {entity: {"items": [i for i in self.items[entity] if i.get("status", "needs_action") in wanted]}}

    def _write(self, name: str):  # noqa: ANN202
        async def handler(call_: ServiceCall) -> None:
            self.writes.append(name)

        return handler


@pytest.fixture
def lists(hass: HomeAssistant) -> Lists:
    return Lists(hass)


REAL_SCHEDULE_MACROS = FoodIntakeManager._schedule_macros
REAL_REPLY_MACROS = FoodIntakeManager._estimate_macros_for_reply


@pytest.fixture(autouse=True)
def no_macro_timer() -> Generator[None]:
    """The delayed macro estimate would ask the scripted AI; macro tests call it themselves."""
    async def _skip(self: FoodIntakeManager) -> None:
        return None

    with (
        patch.object(FoodIntakeManager, "_schedule_macros", lambda self: None),
        patch.object(FoodIntakeManager, "_estimate_macros_for_reply", _skip),
    ):
        yield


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
) -> MockConfigEntry:
    """A loaded Food Intake entry with a fake AI, no weights and no preperoni services.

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


SHORTHAND = re.compile(r"\b(kcal|kg|g|ml|l|pcs)\b|[%/]")


@pytest.fixture(autouse=True)
def speech_is_spoken() -> Generator[None]:
    """Every speech string any test produces must be free of unit shorthands, % and /."""
    names = ("log_speech", "status_speech", "pending_question", "nudge_text", "protein_speech")
    originals = {name: getattr(feedback, name) for name in names}

    def checked(name: str) -> Callable[..., str]:
        def wrapper(*args: Any, **kwargs: Any) -> str:
            text: str = originals[name](*args, **kwargs)
            assert not SHORTHAND.search(text), f"{name} says a shorthand: {text!r}"
            return text

        return wrapper

    with patch.multiple(feedback, **{name: checked(name) for name in names}):
        yield


TITLES = {
    "r1": "Linsencurry", "r2": "Grießnockerl", "r3": "Apfelkuchen", "r4": "Rote-Linsen-Tomaten-Suppe",
    "r5": "Gemüsepfanne", "r6": "Käsespätzle", "r7": "Nie gekocht", "r9": "Alter Eintopf",
}
LAST = "plans/2026-47"


def recipe(rid: str) -> dict[str, Any]:
    return {**REAL_RECIPE, "id": rid, "title": TITLES[rid], "ingredients": [{"name": f"Zutat {rid}", "quantity": 1, "unit": "g", "raw": f"1 g Zutat {rid}"}]}


@pytest.fixture
def week(hass: HomeAssistant, setup: Any, plan: FakePlan, preperoni: FakePreperoni, lists: Lists) -> FakePlan:
    """This week r1 (today), r2 discarded, r3, r4, r6 cooked; last week r5 cooked and r7 not; r9 only eaten."""
    preperoni.recipes = [recipe(rid) for rid in TITLES]
    plan.response = {**PLAN, "data": {
        "weekKey": "2026-48", "recipeIds": ["r1", "r2", "r3", "r4", "r6"],
        "days": {"r1": "sat", "r3": "sun"}, "status": {"r2": "discarded", "r6": "cooked"}, "cookedAt": {},
    }}
    plan.by_path[LAST] = {"exists": True, "rev": 3, "data": {
        "weekKey": "2026-47", "recipeIds": ["r5", "r7"], "days": {}, "status": {"r5": "cooked"}, "cookedAt": {},
    }}
    set_today(hass, "Linsencurry", recipe_id="r1", title="Linsencurry", servings=4)
    lists.items["todo.vorrat"] = [
        {"summary": "Skyr", "description": "500 g", "status": "needs_action", "uid": "1"},
        {"summary": "Feta", "description": "200 g", "status": "needs_action", "uid": "2", "due": "2026-11-27"},
    ]
    return plan


@pytest.fixture
def photos(media_dir: Path) -> Path:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "p.jpg").write_bytes(b"\xff\xd8jpeg")
    return folder
