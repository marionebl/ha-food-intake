"""Recipes from the `preperoni` integration. The only module that knows its shapes."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from difflib import SequenceMatcher
import hashlib
import logging
import re
from typing import Any
from urllib.parse import quote

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util

from .const import RECENT_RECIPE_IDS, RECIPE_MATCH_RATIO

_LOGGER = logging.getLogger(__name__)

DOMAIN = "preperoni"
TODAY_ENTITY = "sensor.preperoni_today"
WEEK_ENTITY = "sensor.preperoni_week"
_WEEK = re.compile(r"^\d{4}-\d{1,2}$")
TODAY_KEYWORDS = {"today's meal", "todays meal", "dinner", "lunch", "abendessen", "mittagessen"}
_NO_STATE = {"unknown", "unavailable", ""}
_VALIDATION_ERRORS = (probatio.Invalid, ServiceValidationError)


class UnexpectedShape(ValueError):
    """A preperoni response does not look like anything we know."""


def _title_key(text: str) -> str:
    return text.lower().replace("’", "'").strip()


def recipe_link(base: str, recipe_id: str | None) -> str | None:
    """The web link of a recipe; None without an id or a base address."""
    base = (base or "").strip().rstrip("/")
    if not base or recipe_id in (None, ""):
        return None
    return f"{base}/recipes/{quote(str(recipe_id), safe='')}"


def previous_week(week: str) -> str | None:
    """"2026-48" is followed by "2026-47"; None for anything that is not a week key."""
    if not _WEEK.match(week):
        return None
    year, number = (int(p) for p in week.split("-"))
    try:
        last = date.fromisocalendar(year, number, 1) - timedelta(days=7)
    except ValueError:
        return None
    iso = last.isocalendar()
    return f"{iso.year}-{iso.week:02d}"


def match_candidate(food: str, recipes: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """A planned or cooked recipe for a food text: similar title, or every word of the text is in the title."""
    if found := match_recipe(food, list(recipes)):
        return found
    words = [w for w in _title_key(food).split() if len(w) >= 3]
    if not words:
        return None
    return next((r for r in recipes if all(w in _title_key(r["title"]) for w in words)), None)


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
        raw = item.get("raw")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
        name = next((str(item[k]) for k in ("name", "ingredient", "title", "text") if item.get(k)), None)
        if name is None:
            return None
        parts = [item.get(k) for k in ("amount", "quantity", "unit")]
        quantity = " ".join(
            f"{v:g}" if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v)
            for v in parts if v not in (None, "", "none")
        )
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
        "tags": [t for t in raw.get("tags", []) if isinstance(t, str)] if isinstance(raw.get("tags"), list) else [],
        "photo": raw.get("photo") if isinstance(raw.get("photo"), str) else None,
    }


def ingredients_hash(ingredients: list[str]) -> str:
    """A short fingerprint of an ingredient list, to see when a recipe changed."""
    return hashlib.sha1("\n".join(ingredients).encode()).hexdigest()[:12]


def parse_plan(response: Any) -> dict[str, Any] | None:
    """The week plan from preperoni.doc_get: recipe ids, days and per-recipe status; None without a plan."""
    data = response.get("data") if isinstance(response, Mapping) and response.get("exists") else None
    if not isinstance(data, Mapping):
        return None
    ids = data.get("recipeIds")
    return {
        "week": data.get("weekKey"),
        "recipe_ids": [str(i) for i in ids] if isinstance(ids, list) else [],
        "days": dict(data["days"]) if isinstance(data.get("days"), Mapping) else {},
        "status": dict(data["status"]) if isinstance(data.get("status"), Mapping) else {},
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


def title_groups(
    priority: Sequence[str], entries: list[dict[str, Any]], cached_titles: Mapping[str, str]
) -> tuple[list[str], list[str]]:
    """The priority titles (today, plan, cooked) and the recently eaten ones that are not among them."""
    first: dict[str, str] = {}
    for title in priority:
        first.setdefault(_title_key(title), title)
    rest = [t for t in prompt_titles(entries, cached_titles, None) if _title_key(t) not in first]
    return list(first.values()), rest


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
            "image_url": attrs.get("image_url") if isinstance(attrs.get("image_url"), str) else None,
            "tags": [],
        }

    def today(self) -> dict[str, Any] | None:
        """Today's planned meal from sensor.preperoni_today, if any."""
        return self._today()

    def week(self) -> str | None:
        """The current week key from sensor.preperoni_week."""
        state = self._hass.states.get(WEEK_ENTITY)
        return state.state if state is not None and _WEEK.match(state.state) else None

    async def async_plan(self, week: str | None = None) -> dict[str, Any] | None:
        """The plan of a week (default this week) through preperoni.doc_get; None when it cannot be had."""
        week = week or self.week()
        if week is None or not self._hass.services.has_service(DOMAIN, "doc_get"):
            return None
        try:
            response = await self._hass.services.async_call(
                DOMAIN, "doc_get", {"path": f"plans/{week}"}, blocking=True, return_response=True
            )
        except (HomeAssistantError, *_VALIDATION_ERRORS) as err:
            _LOGGER.warning("Ignoring preperoni.doc_get result: %s", err)
            return None
        return parse_plan(response)

    async def async_get(self, recipe_id: str) -> dict[str, Any] | None:
        """A recipe with its ingredients by id; None when it cannot be had."""
        details = await self.async_details({"id": recipe_id, "title": "", "servings": None, "ingredients": None})
        return details if details and details["title"] else None

    def today_title(self) -> str | None:
        """Title of today's planned meal, if any."""
        today = self._today()
        return today["title"] if today else None

    async def async_match(self, food: str, candidates: Sequence[dict[str, Any]] = ()) -> dict[str, Any] | None:
        """The recipe for a food text: today's meal, then the planned and cooked candidates, then a search."""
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
        if found := match_candidate(food, candidates):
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
            "title": recipe["title"] or details["title"],
            "servings": details["servings"] or recipe["servings"],
            "ingredients": details["ingredients"] or [],
            "tags": details["tags"],
            "photo": details["photo"],
        }

    async def _get_recipe(self, data: dict[str, Any]) -> Any:
        return await self._hass.services.async_call(
            DOMAIN, "get_recipe", data, blocking=True, return_response=True
        )
