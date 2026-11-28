"""Preperoni recipe list and fuzzy matching."""

from __future__ import annotations

from datetime import datetime
from difflib import SequenceMatcher
import logging
from typing import Any

from aiohttp import ClientError

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .const import (
    ALL_TITLES_BELOW,
    RECENT_RECIPE_IDS,
    RECIPE_MATCH_RATIO,
    RECIPE_REFRESH_SECONDS,
)

_LOGGER = logging.getLogger(__name__)


def match_recipe(food: str, recipes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Best recipe whose title is similar enough to the food name."""
    needle = food.lower().strip()
    best, best_ratio = None, RECIPE_MATCH_RATIO
    for recipe in recipes:
        ratio = SequenceMatcher(None, needle, recipe["title"].lower().strip()).ratio()
        if ratio >= best_ratio:
            best, best_ratio = recipe, ratio
    return best


def prompt_titles(*a):
    raise NotImplementedError


def _old_prompt_titles(
    recipes: list[dict[str, Any]], entries: list[dict[str, Any]]
) -> list[str]:
    """Recipe titles for the photo prompt: recently eaten first, then the rest if few."""
    by_id = {r["id"]: r["title"] for r in recipes}
    recent: list[str] = []
    for entry in sorted(entries, key=lambda e: dt_util.parse_datetime(e["ts"]), reverse=True):
        recipe_id = entry.get("recipe_id")
        if recipe_id in by_id and recipe_id not in recent:
            recent.append(recipe_id)
            if len(recent) == RECENT_RECIPE_IDS:
                break
    titles = [by_id[recipe_id] for recipe_id in recent]
    if len(recipes) < ALL_TITLES_BELOW:
        titles += [r["title"] for r in recipes if r["id"] not in recent]
    return titles


class PreperoniClient:
    """Fetches the recipe list, at most once per hour unless forced."""

    def __init__(self, hass: HomeAssistant, url: str, token: str | None) -> None:
        self._hass = hass
        self._url = url.rstrip("/")
        self._token = token
        self._recipes: list[dict[str, Any]] = []
        self._fetched_at: datetime | None = None

    async def async_recipes(self, force: bool = False) -> list[dict[str, Any]]:
        """Return the recipe list; empty without a token."""
        if not self._token:
            return []
        now = dt_util.utcnow()
        fresh = (
            self._fetched_at is not None
            and (now - self._fetched_at).total_seconds() < RECIPE_REFRESH_SECONDS
        )
        if fresh and not force:
            return self._recipes
        # Failures keep the last list so logging still works offline.
        self._fetched_at = now
        try:
            resp = await async_get_clientsession(self._hass).get(
                f"{self._url}/api/admin/list-recipes",
                headers={"Authorization": f"Bearer {self._token}"},
            )
            resp.raise_for_status()
            self._recipes = (await resp.json())["recipes"]
        except (ClientError, KeyError, ValueError, TypeError) as err:
            _LOGGER.warning("Could not load Preperoni recipes: %s", err)
        return self._recipes


class UnexpectedShape(ValueError):
    pass


def parse_search(*a):
    raise NotImplementedError


def parse_recipe(*a):
    raise NotImplementedError
