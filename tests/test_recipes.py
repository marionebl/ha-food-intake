"""Tests for Preperoni access and fuzzy matching."""

from __future__ import annotations

from datetime import datetime, timedelta

from freezegun.api import FrozenDateTimeFactory

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.food_intake.recipes import PreperoniClient, match_recipe, prompt_titles

URL = "https://preperoni.example.com"
LIST = f"{URL}/api/admin/list-recipes"
RECIPES = [
    {"id": "r1", "title": "Lentil Curry", "ingredients": ["lentils"], "servings": 4},
    {"id": "r2", "title": "Pumpkin Soup", "ingredients": ["pumpkin"], "servings": 2},
]


def test_match_is_case_insensitive() -> None:
    assert match_recipe("lentil curry", RECIPES)["id"] == "r1"


def test_match_tolerates_small_differences() -> None:
    assert match_recipe("Lentil curries", RECIPES)["id"] == "r1"


def test_no_match_below_ratio() -> None:
    assert match_recipe("pizza", RECIPES) is None


def test_best_match_wins() -> None:
    recipes = [{"id": "a", "title": "Pumpkin Soup Deluxe"}, {"id": "b", "title": "Pumpkin Soup"}]
    assert match_recipe("pumpkin soup", recipes)["id"] == "b"


def test_match_in_empty_list() -> None:
    assert match_recipe("anything", []) is None


async def test_without_token_nothing_is_requested(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    client = PreperoniClient(hass, URL, None)
    assert await client.async_recipes() == []
    assert aioclient_mock.call_count == 0


async def test_fetch_sends_bearer_token(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(LIST, json={"recipes": RECIPES})
    client = PreperoniClient(hass, URL + "/", "secret-token")
    assert await client.async_recipes() == RECIPES
    method, url, _, headers = aioclient_mock.mock_calls[0]
    assert str(url) == LIST
    assert headers["Authorization"] == "Bearer secret-token"


async def test_list_is_cached_for_an_hour(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    aioclient_mock.get(LIST, json={"recipes": RECIPES})
    client = PreperoniClient(hass, URL, "t")
    await client.async_recipes()
    freezer.tick(timedelta(minutes=59))
    await client.async_recipes()
    assert aioclient_mock.call_count == 1
    freezer.tick(timedelta(minutes=2))
    await client.async_recipes()
    assert aioclient_mock.call_count == 2


async def test_force_reloads(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(LIST, json={"recipes": RECIPES})
    client = PreperoniClient(hass, URL, "t")
    await client.async_recipes()
    await client.async_recipes(force=True)
    assert aioclient_mock.call_count == 2


async def test_failed_refresh_keeps_the_last_list(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    aioclient_mock.get(LIST, json={"recipes": RECIPES})
    client = PreperoniClient(hass, URL, "t")
    await client.async_recipes()
    aioclient_mock.clear_requests()
    aioclient_mock.get(LIST, status=500)
    freezer.tick(timedelta(hours=2))
    assert await client.async_recipes() == RECIPES


async def test_failure_without_cache_gives_empty_list(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(LIST, status=401)
    client = PreperoniClient(hass, URL, "wrong")
    assert await client.async_recipes() == []


def _recipes(n: int) -> list[dict]:
    return [{"id": f"r{i}", "title": f"Recipe {i}"} for i in range(n)]


def _entries(*recipe_ids: str | None) -> list[dict]:
    """Entries oldest first, one per id, an hour apart."""
    start = datetime(2026, 10, 1, tzinfo=dt_util.UTC)
    return [
        {"recipe_id": rid, "ts": (start + timedelta(hours=i)).isoformat()}
        for i, rid in enumerate(recipe_ids)
    ]


def test_titles_below_200_recipes_list_everything_recent_first() -> None:
    titles = prompt_titles(_recipes(5), _entries("r1", "r3", None))
    assert titles == ["Recipe 3", "Recipe 1", "Recipe 0", "Recipe 2", "Recipe 4"]


def test_titles_from_200_recipes_on_list_only_recent_ones() -> None:
    titles = prompt_titles(_recipes(200), _entries("r1", "r3"))
    assert titles == ["Recipe 3", "Recipe 1"]


def test_recent_titles_are_distinct_and_capped_at_30() -> None:
    ids = [f"r{i}" for i in range(40)] + ["r0"]
    titles = prompt_titles(_recipes(300), _entries(*ids))
    assert len(titles) == 30
    assert titles[0] == "Recipe 0"
    assert titles[1] == "Recipe 39"
    assert len(set(titles)) == 30


def test_titles_ignore_recipes_that_no_longer_exist() -> None:
    assert prompt_titles(_recipes(2), _entries("gone", "r1")) == ["Recipe 1", "Recipe 0"]
