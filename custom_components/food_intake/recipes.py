"""Recipes from the `preperoni` integration. The only module that knows its shapes."""

from __future__ import annotations

from collections.abc import Mapping
from difflib import SequenceMatcher
import logging
from typing import Any

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util

from .const import RECENT_RECIPE_IDS, RECIPE_MATCH_RATIO

_LOGGER = logging.getLogger(__name__)

DOMAIN = "preperoni"
TODAY_ENTITY = "sensor.preperoni_today"
TODAY_KEYWORDS = {"today's meal", "todays meal", "dinner", "lunch", "abendessen", "mittagessen"}
_NO_STATE = {"unknown", "unavailable", ""}
_VALIDATION_ERRORS = (probatio.Invalid, ServiceValidationError)


class UnexpectedShape(ValueError):
    """A preperoni response does not look like anything we know."""


def _title_key(text: str) -> str:
    return text.lower().replace("’", "'").strip()


def match_recipe(food: str, recipes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Best recipe whose title is similar enough to the food name."""
    needle = _title_key(food)
    best, best_ratio = None, RECIPE_MATCH_RATIO
    for recipe in recipes:
        ratio = SequenceMatcher(None, needle, _title_key(recipe["title"])).ratio()
        if ratio >= best_ratio:
            best, best_ratio = recipe, ratio
    return best


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _ingredient(item: Any) -> str | None:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        name = next((str(item[k]) for k in ("name", "ingredient", "title", "text") if item.get(k)), None)
        if name is None:
            return None
        quantity = " ".join(str(item[k]) for k in ("amount", "quantity", "unit") if item.get(k) not in (None, ""))
        return f"{quantity} {name}".strip()
    return None


def _ingredients(value: Any) -> list[str] | None:
    if not isinstance(value, list):
        return None
    return [text for item in value if (text := _ingredient(item))]


def _normalise(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    recipe_id = raw.get("id", raw.get("recipe_id"))
    title = raw.get("title") or raw.get("name")
    if recipe_id in (None, "") or not isinstance(title, str) or not title.strip():
        return None
    return {
        "id": str(recipe_id),
        "title": title.strip(),
        "servings": _number(raw.get("servings")),
        "ingredients": _ingredients(raw.get("ingredients")),
    }


def _describe(response: Any) -> str:
    keys = sorted(map(str, response)) if isinstance(response, Mapping) else type(response).__name__
    return f"unexpected response, keys: {keys}"


def parse_search(response: Any) -> list[dict[str, Any]]:
    """Recipes from a search response: a list under `recipes` or `results`, or a list."""
    items = response if isinstance(response, list) else None
    if isinstance(response, Mapping):
        items = next((response[k] for k in ("recipes", "results") if isinstance(response.get(k), list)), None)
    if items is None:
        raise UnexpectedShape(_describe(response))
    return [recipe for item in items if (recipe := _normalise(item))]


def parse_recipe(response: Any) -> dict[str, Any]:
    """One recipe from a get_recipe response: under `recipe` or at the top level."""
    candidate = response.get("recipe") if isinstance(response, Mapping) else None
    recipe = _normalise(candidate if isinstance(candidate, dict) else response)
    if recipe is None:
        raise UnexpectedShape(_describe(response))
    return recipe


def prompt_titles(
    entries: list[dict[str, Any]], cached_titles: Mapping[str, str], today_title: str | None
) -> list[str]:
    """Titles for the photo prompt: today's meal, then the 30 most recent recipes eaten."""
    titles = [today_title] if today_title else []
    seen: set[str] = set()
    for entry in sorted(entries, key=lambda e: dt_util.parse_datetime(e["ts"]), reverse=True):
        recipe_id = entry.get("recipe_id")
        if recipe_id and recipe_id not in seen:
            seen.add(recipe_id)
            titles.append(cached_titles.get(recipe_id) or entry["food"])
            if len(seen) == RECENT_RECIPE_IDS:
                break
    unique: dict[str, str] = {}
    for title in titles:
        unique.setdefault(_title_key(title), title)
    return list(unique.values())


class RecipeSource:
    """Finds recipes through preperoni.search, preperoni.get_recipe and sensor.preperoni_today."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._noted_missing = False

    def _available(self) -> bool:
        if self._hass.services.has_service(DOMAIN, "search"):
            return True
        if not self._noted_missing:
            self._noted_missing = True
            _LOGGER.debug("The preperoni integration is not installed; skipping recipe matching")
        return False

    def _today(self) -> dict[str, Any] | None:
        state = self._hass.states.get(TODAY_ENTITY)
        if state is None:
            return None
        attrs = state.attributes
        title = next(
            (t.strip() for t in (attrs.get("title"), attrs.get("name"), state.state)
             if isinstance(t, str) and t.strip() and t not in _NO_STATE),
            None,
        )
        if title is None:
            return None
        recipe_id = attrs.get("id", attrs.get("recipe_id"))
        return {
            "id": str(recipe_id) if recipe_id not in (None, "") else None,
            "title": title,
            "servings": _number(attrs.get("servings")),
            "ingredients": _ingredients(attrs.get("ingredients")),
        }

    def today_title(self) -> str | None:
        """Title of today's planned meal, if any."""
        today = self._today()
        return today["title"] if today else None

    async def async_match(self, food: str) -> dict[str, Any] | None:
        """The recipe for a food text: today's meal first, then a search."""
        if not self._available():
            return None
        today = self._today()
        if today and (
            _title_key(food) in TODAY_KEYWORDS
            or SequenceMatcher(None, _title_key(food), _title_key(today["title"])).ratio()
            >= RECIPE_MATCH_RATIO
        ):
            if today["id"]:
                return today
            if found := await self._search(today["title"]):
                return found
        return await self._search(food)

    async def _search(self, query: str) -> dict[str, Any] | None:
        try:
            response = await self._hass.services.async_call(
                DOMAIN, "search", {"query": query}, blocking=True, return_response=True
            )
            return match_recipe(query, parse_search(response))
        except (HomeAssistantError, *_VALIDATION_ERRORS, UnexpectedShape) as err:
            _LOGGER.warning("Ignoring preperoni.search result: %s", err)
            return None

    async def async_details(self, recipe: dict[str, Any]) -> dict[str, Any] | None:
        """The recipe with ingredients, or None when they cannot be had."""
        if recipe["ingredients"] is not None:
            return recipe
        if not self._hass.services.has_service(DOMAIN, "get_recipe"):
            _LOGGER.warning("preperoni.get_recipe is not available")
            return None
        try:
            try:
                response = await self._get_recipe({"recipe_id": recipe["id"]})
            except _VALIDATION_ERRORS:
                response = await self._get_recipe({"id": recipe["id"]})
            details = parse_recipe(response)
        except (HomeAssistantError, *_VALIDATION_ERRORS, UnexpectedShape) as err:
            _LOGGER.warning("Ignoring preperoni.get_recipe result: %s", err)
            return None
        return {
            **recipe,
            "servings": details["servings"] or recipe["servings"],
            "ingredients": details["ingredients"] or [],
        }

    async def _get_recipe(self, data: dict[str, Any]) -> Any:
        return await self._hass.services.async_call(
            DOMAIN, "get_recipe", data, blocking=True, return_response=True
        )
