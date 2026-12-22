"""Logging, status and the adaptive budget on top of the store."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping
from datetime import date, datetime, time, timedelta
from difflib import SequenceMatcher
from pathlib import PurePosixPath
import asyncio
import logging
import math
import posixpath
from statistics import median
from time import monotonic
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.components.http.auth import async_sign_path
from homeassistant.components.media_source import generate_media_source_id, is_media_source_id
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from . import containers as boxes, context, customfoods, feedback, foodkeys, macros, mealideas, meals, protein, query, snack, standard_meals, vessels as registry
from .daily_log import BUDGET_FIELDS, row_from_status, totals
from .ai import AIClient
from .active import async_active_energy
from .budget import (
    MIN_COMPLETE_DAY_KCAL,
    WINDOW_DAYS,
    TdeeEstimate,
    blend_tdee,
    activity_bonus,
    compute_base_budget,
    compute_range,
    is_fast_day,
    range_position,
    effective_goal,
    target_date,
    target_reached,
    to_target,
    compute_tdee,
    daily_last,
    trend_weights,
)
from .const import (
    COLORS,
    DEFAULT_RANGE_ABOVE,
    EXPORT_URL,
    FALLBACK_WEIGHT_KG,
    HINT_ROUND_MINUTES,
    LOW_KCAL_DRINK,
    MACRO_BATCH,
    MACRO_DELAY_S,
    MACRO_MAX_DAYS,
    SHOPPING_ENTITY,
    MEAL_CACHE_MINUTES,
    RECIPE_POOL_MAX,
    RECOGNITION_CACHE_MINUTES,
    MEAL_CANDIDATES_MAX,
    MEAL_DEFAULT_COUNT,
    SNACK_CACHE_MINUTES,
    STOCK_ENTITY,
    MAX_ENTRY_WATER_ML,
    MAX_HINT_EXCESS,
    MET_BIKE,
    MET_WALK,
    PROJECTION_DAYS,
    PROJECTION_FROM_HOUR,
    PROJECTION_MIN_DAYS,
    PROJECTION_TO_HOUR,
    TOMORROW_FROM_HOUR,
    NUDGE_MAX_AGE_HOURS,
    WATER_NUDGE_HOURS,
    DEFAULT_RANGE_BELOW,
    CONF_AI_TASK_ENTITY,
    CONF_FAST_START,
    CONF_FAST_WEEKDAYS,
    CONF_GOAL_KG_PER_WEEK,
    CONF_RANGE_ABOVE,
    CONF_RANGE_BELOW,
    CONF_START_BUDGET,
    CONF_TARGET_WEIGHT,
    CONF_EATING_OUT_PER_WEEK,
    CONF_PREPERONI_URL,
    CONF_WATER_GOAL,
    DEFAULT_EATING_OUT_PER_WEEK,
    DEFAULT_PREPERONI_URL,
    DEFAULT_WATER_GOAL_ML,
    CONF_ACTIVE_ENERGY_ENTITY,
    CONF_WEIGHT_ENTITY,
    HEALTH_GRACE_MINUTES,
    HEALTH_WINDOW_DAYS,
)
from .days import day_bounds, day_of
from .health import entry_items, is_locked, weight_item
import uuid
from .openfoodfacts import SOURCE_DB, OffError, async_fetch, async_search, density_color
from .recipes import RecipeSource, ingredients_hash, previous_week, recipe_link, title_groups
from .storage import FoodIntakeStore, make_entry
from .suggest import lighter_swap, normalise_food, suggest
from .weights import async_weight_readings

_LOGGER = logging.getLogger(__name__)

SNACK_TIMEOUT = 20  # seconds; status and log replies must not wait longer
MEAL_TIMEOUT = 20  # seconds, the same for meal ideas

CALIBRATION_ENTRIES = 10
SIMILAR_NAME_RATIO = 0.6
AVG_DAYS = 7
PORTION_UNITS = {"portion", "serving", "piece"}
SEARCH_LIMIT_MAX = 10
SEARCH_CACHE_SECONDS = 3600
PLAIN_WATER = {
    "water", "tap water", "still water", "sparkling water", "mineral water",
    "wasser", "leitungswasser", "mineralwasser", "stilles wasser", "sprudelwasser",
}
ML_PER_UNIT = {"ml": 1, "l": 1000}
DEFAULT_UNIT = "portion"
PROPOSAL_ONLY = ("lighter_swap", "kind", "scale", "link_food", "visual")
GRAMS = {"g": 1, "kg": 1000}
NO_AI_DRINKS = ("glass", "cup", "mug", "bottle")


def plain_water_ml(
    food: str, amount: float, unit: str, known: Mapping[str, Mapping[str, Any]] | None = None
) -> int | None:
    """Millilitres when this is plain water in ml, l or a container of known size."""
    if " ".join(food.lower().split()) not in PLAIN_WATER:
        return None
    factor = ML_PER_UNIT.get(unit.strip().lower())
    if factor is not None:
        return round(amount * factor)
    return boxes.container_ml(known or {}, unit, amount)


def _minutes(active_kcal: float, met: float, weight_kg: float) -> int:
    """Minutes of an activity that burn active_kcal, rounded up to 5."""
    per_minute = (met - 1) * weight_kg * 3.5 / 200
    return math.ceil(active_kcal / per_minute / HINT_ROUND_MINUTES) * HINT_ROUND_MINUTES


def activity_hint(kind: str, excess: int, weight_kg: float) -> dict[str, Any] | None:
    """Walk and bike minutes that balance excess kcal; the budget credits half the active energy."""
    if not 1 <= excess <= MAX_HINT_EXCESS:
        return None
    needed = 2 * excess
    return {
        "kind": kind,
        "excess": excess,
        "active_kcal_needed": needed,
        "walk_minutes": _minutes(needed, MET_WALK, weight_kg),
        "bike_minutes": _minutes(needed, MET_BIKE, weight_kg),
    }


def grams_per(unit: str) -> int:
    """Grams per unit for a weight Mario says; only g and kg make sense."""
    factor = GRAMS.get(unit.strip().lower())
    if factor is None:
        raise ServiceValidationError("Give the weight in g or kg")
    return factor


def _check_water(water_ml: int) -> None:
    if water_ml > MAX_ENTRY_WATER_ML:
        raise ServiceValidationError("That is more than 5 litres in one entry")


def _essentials(entry: dict[str, Any]) -> dict[str, Any]:
    return {k: entry[k] for k in ("food", "amount", "unit", "kcal")}


def _protein(nutrition: dict[str, Any], servings: float) -> float | None:
    value = nutrition.get("protein_g")
    return None if value is None else round(value * servings, 1)


def _grams(nutrition: dict[str, Any], key: str, servings: float) -> float | None:
    value = nutrition.get(key)
    return None if value is None else round(value * servings, 1)


def _scale_protein(entry: dict[str, Any], ratio: float) -> None:
    for key in macros.KEYS:
        if entry.get(key) is not None:
            entry[key] = round(entry[key] * ratio, 1)


def _ts(entry: dict[str, Any]) -> datetime:
    parsed = dt_util.parse_datetime(entry["ts"])
    assert parsed is not None
    return parsed


class FoodIntakeManager:
    """All behaviour behind the services, the HTTP endpoint and the sensors."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, store: FoodIntakeStore) -> None:
        self.hass = hass
        self._entry = entry
        self.store = store
        conf = self._conf
        self._ai = AIClient(hass, conf[CONF_AI_TASK_ENTITY])
        self._recipes = RecipeSource(hass)
        self._precompute_lock = asyncio.Lock()
        self._macro_lock = asyncio.Lock()
        self._macro_timer: Callable[[], None] | None = None
        self._live: dict[date, dict[str, Any]] = {}  # last live log row of recent days
        self._searches: dict[tuple[str, int], tuple[float, list[dict[str, Any]]]] = {}
        self.on_change: Callable[[], Awaitable[None]] | None = None
        self.last_tdee: TdeeEstimate | None = None
        self._tdee_cache: tuple[date, TdeeEstimate] | None = None
        self._snack_cache: dict[date, dict[str, Any]] = {}
        self._meal_cache: dict[tuple[date, str], dict[str, Any]] = {}
        self._pool_cache: dict[str, Any] | None = None
        self._stock_cache: dict[str, Any] | None = None

    @property
    def _conf(self) -> dict[str, Any]:
        return {**self._entry.data, **self._entry.options}

    def _is_fast(self, day: date) -> bool:
        start = self._conf.get(CONF_FAST_START)
        return is_fast_day(
            day,
            self._conf.get(CONF_FAST_WEEKDAYS) or [],
            date.fromisoformat(start) if start else None,
        )

    async def _changed(self) -> None:
        # Past days may now be complete, so a start-value estimate must be redone.
        if self._tdee_cache and self._tdee_cache[1].source == "start":
            self._tdee_cache = None
        if self.on_change:
            await self.on_change()

    # --- calibration ---------------------------------------------------

    def _recipe_history(self, recipe_id: str) -> list[str]:
        past = [e for e in self.store.entries if e["recipe_id"] == recipe_id]
        return [
            f"- {e['amount']:g} {e['unit']}: {e['kcal']} kcal"
            for e in past[-CALIBRATION_ENTRIES:]
        ]

    def _similar_history(self, food: str) -> list[str]:
        needle = normalise_food(food)
        past = [
            e
            for e in self.store.entries
            if SequenceMatcher(None, needle, normalise_food(e["food"])).ratio()
            >= SIMILAR_NAME_RATIO
        ]
        return [
            f"- {e['food']}: {e['amount']:g} {e['unit']}, {e['kcal']} kcal"
            for e in past[-CALIBRATION_ENTRIES:]
        ]

    async def _nutrition(
        self, recipe: dict[str, Any], allow_ai: bool = True
    ) -> tuple[dict[str, Any] | None, bool]:
        """The cached or newly estimated per-serving nutrition of a recipe, and whether it is new.

        A cached estimate stands while the ingredients are unknown or unchanged; None if the
        recipe is unusable (or not cached, without the AI).
        """
        cached = self.store.get_recipe(recipe["id"])
        ingredients = recipe.get("ingredients")
        digest = ingredients_hash(ingredients) if ingredients is not None else None
        if cached and (digest is None or cached.get("ingredients_hash") == digest):
            return cached, False
        if not allow_ai:
            return None, False
        if ingredients is None:
            details = await self._recipes.async_details(recipe)
            if details is None:
                return cached, False
            recipe, digest = details, ingredients_hash(details["ingredients"])
            if cached and cached.get("ingredients_hash") == digest:
                return cached, False
        estimate = await self._ai.async_estimate_recipe(recipe)
        await self.store.async_set_recipe(
            recipe["id"], title=recipe["title"], kcal_per_serving=estimate["kcal_per_serving"],
            color=estimate["color"], protein_g=estimate["protein_g"], carbs_g=estimate["carbs_g"],
            fat_g=estimate["fat_g"], ingredients_hash=digest,
        )
        return self.store.get_recipe(recipe["id"]), True

    def _servings_of(self, amount: float, unit: str) -> float | None:
        """How many recipe servings an amount is: servings and portions as said, plates and bowls by factor."""
        word = boxes.canonical_unit(unit)
        if word in ("serving", "servings", "portion", "portions"):
            return amount
        if word in boxes.FOOD_CONTAINERS:
            return amount * self.containers().get(word, {}).get("factor", 1.0)
        return None

    async def async_recipe_nutrition(self, recipe_id: str) -> dict[str, Any]:
        """Per-serving kcal, protein, carbs and fat of a recipe; one AI call the first time."""
        recipe = await self._recipes.async_get(recipe_id)
        if recipe is None:
            raise ServiceValidationError(f"Unknown recipe {recipe_id}")
        record, fresh = await self._nutrition(recipe)
        assert record is not None
        if fresh:
            await self._changed()
        return {
            "recipe_id": recipe_id, "title": recipe["title"], "servings": recipe["servings"],
            "kcal_per_serving": record["kcal_per_serving"], "protein_g_per_serving": record.get("protein_g"),
            "carbs_g_per_serving": record.get("carbs_g"), "fat_g_per_serving": record.get("fat_g"),
            "color": record["color"], "cached": not fresh,
        }

    async def async_precompute_plan(self) -> None:
        """Estimate the nutrition of this week's plan recipes that are not discarded."""
        async with self._precompute_lock:
            plan = await self._recipes.async_plan()
            fresh = False
            for recipe_id in plan["recipe_ids"] if plan else []:
                if plan["status"].get(recipe_id) == "discarded":
                    continue
                try:
                    recipe = await self._recipes.async_get(recipe_id)
                    if recipe:
                        fresh = (await self._nutrition(recipe))[1] or fresh
                except HomeAssistantError as err:
                    _LOGGER.warning("No nutrition for recipe %s: %s", recipe_id, err)
            if fresh:
                await self._changed()

    def recipe_url(self, recipe_id: str | None) -> str | None:
        """The web link of a recipe from the Preperoni address option."""
        return recipe_link(self._conf.get(CONF_PREPERONI_URL, DEFAULT_PREPERONI_URL), recipe_id)

    def _entry_view(self, entry: dict[str, Any]) -> dict[str, Any]:
        """A stored entry for a response: with its recipe link and the Health lock, both derived."""
        return {**self._with_url(entry), "locked": is_locked(entry)}

    def _with_url(self, item: dict[str, Any]) -> dict[str, Any]:
        """An entry or proposal with the link of its recipe; the link is derived, never stored."""
        return {**item, "recipe_url": self.recipe_url(item.get("recipe_id"))}

    def _todays_meal(self) -> dict[str, Any] | None:
        """The planned meal of today with its cached nutrition; never asks the AI."""
        today = self._recipes.today()
        if today is None:
            return None
        cached = self.store.get_recipe(today["id"]) if today["id"] else None
        portion = mealideas.my_portion(self._cached_meal(day_of(dt_util.now()), "lunch") or [])
        return {
            "title": today["title"], "recipe_id": today["id"], "url": self.recipe_url(today["id"]),
            "image_url": today.get("image_url"),
            "kcal_per_serving": cached["kcal_per_serving"] if cached else None,
            "protein_g_per_serving": cached.get("protein_g") if cached else None,
            "carbs_g_per_serving": cached.get("carbs_g") if cached else None,
            **({"my_portion": portion[0], "my_portion_kcal": portion[1]} if portion else {}),
        }

    def _about(self, now: datetime) -> str:
        """The "About Mario's eating" block for estimates."""
        foods = context.frequent_foods(self.store.entries, now)
        block = context.eating_block(foods, self.store.corrections)
        return "\n".join(
            filter(None, [block, boxes.sentence(self.containers()), customfoods.about_text(self.store.foods)])
        )

    # --- evening snack idea --------------------------------------------

    def _snack_signature(self, day: date) -> tuple[tuple[str, int], ...]:
        entries = self.store.entries_between(*day_bounds(day))
        return tuple((e["id"], e["kcal"]) for e in entries)

    def _cached_snack(self, day: date) -> dict[str, Any] | None:
        """The idea of today while it is under an hour old and no entry changed."""
        cached = self._snack_cache.get(day)
        if cached is None:
            return None
        fresh = dt_util.utcnow() - cached["at"] < timedelta(minutes=SNACK_CACHE_MINUTES)
        if fresh and cached["signature"] == self._snack_signature(day):
            return cached["idea"]  # type: ignore[no-any-return]
        return None

    async def _open_items(self, entity_id: str) -> list[dict[str, Any]]:
        """Open items of a to-do list; empty when it cannot be read."""
        try:
            response = await self.hass.services.async_call(
                "todo", "get_items", {"entity_id": entity_id, "status": ["needs_action"]},
                blocking=True, return_response=True,
            )
        except HomeAssistantError as err:
            _LOGGER.debug("Cannot read %s: %s", entity_id, err)
            return []
        items: list[dict[str, Any]] = (response or {}).get(entity_id, {}).get("items", [])
        return items

    async def _stock_lines(self, today: date) -> list[str]:
        """Open items of the stock list; empty when it cannot be read."""
        return snack.stock_lines(await self._open_items(STOCK_ENTITY), today)

    async def async_protein_plan(self) -> dict[str, Any]:
        """Add-ons for this week's low-protein meals and a shopping draft; nothing is written."""
        plan = await self._recipes.async_plan()
        if plan is None:
            return {"low_protein": [], "shopping_draft": [], "speech": "I can't see this week's plan."}
        meals: list[dict[str, Any]] = []
        for recipe_id in plan["recipe_ids"]:
            if plan["status"].get(recipe_id) == "discarded":
                continue
            try:
                recipe = await self._recipes.async_get(recipe_id)
                record = (await self._nutrition(recipe))[0] if recipe else None
            except HomeAssistantError as err:
                _LOGGER.warning("No nutrition for recipe %s: %s", recipe_id, err)
                continue
            grams = record.get("protein_g") if record else None
            if recipe and record and grams is not None and grams < protein.LOW_G:
                meals.append({
                    "recipe_id": recipe_id, "title": recipe["title"], "day": plan["days"].get(recipe_id),
                    "kcal_per_serving": record["kcal_per_serving"], "protein_g_per_serving": grams,
                })
        chosen = protein.assign([m["protein_g_per_serving"] for m in meals])
        draft = protein.draft(
            protein.totals(chosen), await self._open_items(STOCK_ENTITY), await self._open_items(SHOPPING_ENTITY)
        )
        return {
            "low_protein": [{**m, "add_on": a} for m, a in zip(meals, chosen)],
            "shopping_draft": draft,
            "speech": feedback.protein_speech(len(meals), [{**d, "name": protein.ADDONS[d["key"]].name} for d in draft]),
        }

    async def _snack(
        self, status: dict[str, Any], compute: bool, force: bool = False
    ) -> dict[str, Any] | None:
        """The snack idea for today's status: from the cache, or with one AI call when allowed."""
        now = dt_util.now()
        today = day_of(now)
        if status["date"] != today.isoformat() or status["fast_day"] or status["sick_day"]:
            return None
        gap = status["range_low"] - status["eaten"]
        if not (gap > 0 if force else snack.wanted(status, now)):
            return None
        if cached := self._cached_snack(today):
            return cached
        if not compute:
            return None
        stock = await self._stock_lines(today)
        if not stock:
            return None
        mid = round((status["range_low"] + status["range_high"]) / 2) - status["eaten"]
        lines = [
            f"{dt_util.as_local(_ts(e)).strftime('%H:%M')} {e['food']} {e['kcal']} kcal"
            for e in status["entries"]
        ]
        try:
            async with asyncio.timeout(SNACK_TIMEOUT):
                idea = await self._ai.async_suggest_snack(gap, mid, lines, stock, self._about(now))
        except (HomeAssistantError, TimeoutError) as err:
            if force:
                if isinstance(err, TimeoutError):
                    raise HomeAssistantError("The snack idea took too long") from err
                raise
            _LOGGER.warning("No snack idea: %s", err or "the AI took too long")
            return None
        idea = {**idea, "gap": gap, "speech": snack.speech(idea, gap)}
        self._snack_cache = {
            today: {"at": dt_util.utcnow(), "signature": self._snack_signature(today), "idea": idea}
        }
        await self._changed()  # the context text has it now
        return idea

    async def async_suggest_snack(self) -> dict[str, Any]:
        """A snack idea now, whatever the time, while he is below the range."""
        status = await self.async_status()
        idea = await self._snack(status, compute=True, force=True)
        return {"snack_idea": idea, "speech": idea["speech"] if idea else ""}

    # --- lunch and dinner ideas ----------------------------------------

    def _cached_meal(self, day: date, meal: str, count: int = 1) -> list[dict[str, Any]] | None:
        """The ideas of a meal while they are under 30 minutes old, no entry changed and enough were asked."""
        cached = self._meal_cache.get((day, meal))
        if cached is None or cached["count"] < count:
            return None
        fresh = dt_util.utcnow() - cached["at"] < timedelta(minutes=MEAL_CACHE_MINUTES)
        if fresh and cached["signature"] == self._snack_signature(day):
            return cached["ideas"][:max(count, MEAL_DEFAULT_COUNT)]  # type: ignore[no-any-return]
        return None

    async def _recipe_pool(self) -> list[dict[str, Any]]:
        """The plan's recipes that are not discarded (planned first, then cooked ones of this and last week).

        Kept for ten minutes per tracker day and week; each entry has id, title, when, cooked and the recipe.
        """
        week = self._recipes.week()
        key = (day_of(dt_util.now()), week)
        cache = self._pool_cache
        if cache and cache["key"] == key and dt_util.utcnow() - cache["at"] < timedelta(minutes=RECOGNITION_CACHE_MINUTES):
            return cache["pool"]  # type: ignore[no-any-return]
        wanted: dict[str, tuple[str, bool]] = {}
        if week is not None:
            plan = await self._recipes.async_plan(week)
            last_week = previous_week(week)
            last = await self._recipes.async_plan(last_week) if last_week else None
            for rid in (plan or {}).get("recipe_ids", []):
                status = plan["status"].get(rid)
                if status != "discarded" and status != "cooked":
                    wanted.setdefault(rid, (plan["days"].get(rid) or "this week", False))
            for source in (plan, last):
                for rid in (source or {}).get("recipe_ids", []):
                    if source["status"].get(rid) == "cooked":
                        wanted.setdefault(rid, ("cooked", True))
        pool: list[dict[str, Any]] = []
        for rid, (when, cooked) in list(wanted.items())[: 2 * RECIPE_POOL_MAX]:
            try:
                recipe = await self._recipes.async_get(rid)
            except HomeAssistantError as err:
                _LOGGER.debug("No recipe %s for the plan: %s", rid, err)
                continue
            if recipe:
                pool.append({"id": rid, "title": recipe["title"], "when": when, "cooked": cooked, "recipe": recipe})
        self._pool_cache = {"key": key, "at": dt_util.utcnow(), "pool": pool}
        return pool

    async def _stock_prior(self, today: date) -> list[str]:
        """The stock lines for recognising food, read at most every ten minutes."""
        cache = self._stock_cache
        if cache and cache["day"] == today and dt_util.utcnow() - cache["at"] < timedelta(minutes=RECOGNITION_CACHE_MINUTES):
            return cache["lines"]  # type: ignore[no-any-return]
        lines = await self._stock_lines(today)
        self._stock_cache = {"day": today, "at": dt_util.utcnow(), "lines": lines}
        return lines

    async def _planned_meals(self) -> list[dict[str, Any]]:
        """Today's meal first, then the plan's other meals that are neither discarded nor cooked."""
        found: list[tuple[str | None, str, str, dict[str, Any] | None]] = []
        if today := self._recipes.today():
            try:
                full = await self._recipes.async_get(today["id"]) if today["id"] else None
            except HomeAssistantError as err:
                _LOGGER.debug("No recipe %s for meal ideas: %s", today["id"], err)
                full = None
            found.append((today["id"], today["title"], "today", full))
        for entry in await self._recipe_pool():
            if not entry["cooked"] and not any(entry["id"] == f[0] for f in found):
                found.append((entry["id"], entry["title"], entry["when"], entry["recipe"]))
        meals_: list[dict[str, Any]] = []
        for recipe_id, title, when, recipe in found[: MEAL_CANDIDATES_MAX + 1]:
            record = None
            try:
                record = (await self._nutrition(recipe, allow_ai=False))[0] if recipe else None
            except HomeAssistantError as err:
                _LOGGER.debug("No nutrition for %s in meal ideas: %s", recipe_id, err)
            if title:
                meals_.append({
                    "id": recipe_id, "title": title, "when": when, "kcal": record["kcal_per_serving"] if record else None,
                    "protein_g": record.get("protein_g") if record else None,
                    "carbs_g": record.get("carbs_g") if record else None,
                })
        return meals_

    async def _meal_ideas(
        self, status: dict[str, Any], meal: str, compute: bool, force: bool = False, count: int = MEAL_DEFAULT_COUNT
    ) -> list[dict[str, Any]] | None:
        """Ideas for a meal from the cache, or with one AI call when allowed; None when there are none."""
        now = dt_util.now()
        today = day_of(now)
        if status["date"] != today.isoformat() or status["fast_day"] or status["sick_day"]:
            return None
        if cached := self._cached_meal(today, meal, count):
            return cached
        if not compute:
            return None
        planned = [] if meal == "dinner" else await self._planned_meals()  # dinner is a quick meal
        stock = await self._stock_lines(today)
        if not planned and not stock:
            return None
        mid = round((status["range_low"] + status["range_high"]) / 2) - status["eaten"]
        lines = [
            f"{dt_util.as_local(_ts(e)).strftime('%H:%M')} {e['food']} {e['kcal']} kcal" for e in status["entries"]
        ]
        left = (status["range_low"] - status["eaten"], mid, status["range_high"] - status["eaten"])
        target = mealideas.meal_target(meal, status["eaten"] + mid, mid) if meal in ("lunch", "dinner") else None
        takeout = "none"
        if status["eating_out_left"] > 0:
            takeout = "include" if meal == "dinner" and today.weekday() in (4, 5) else "fallback"
        try:
            async with asyncio.timeout(MEAL_TIMEOUT):
                found = await self._ai.async_suggest_meal(
                    meal, count, left, lines, mealideas.plan_lines(planned), stock, self._about(now), takeout, target
                )
        except (HomeAssistantError, TimeoutError) as err:
            if force:
                if isinstance(err, TimeoutError):
                    raise HomeAssistantError("The meal ideas took too long") from err
                raise
            _LOGGER.warning("No meal ideas: %s", err or "the AI took too long")
            return None
        found = mealideas.plain_titles(
            found, [m["title"] for m in planned], next((m["title"] for m in planned if m["when"] == "today"), "")
        )
        ids = {m["title"].lower(): m["id"] for m in planned if m.get("id")}
        ideas = [{"meal": meal, **idea, **self._idea_recipe(idea, ids)} for idea in found]
        self._meal_cache = {
            **{k: v for k, v in self._meal_cache.items() if k[0] == today},
            (today, meal): {"at": dt_util.utcnow(), "signature": self._snack_signature(today), "ideas": ideas, "count": count},
        }
        await self._changed()  # the context text and the sensor have them now
        return ideas

    def _idea_recipe(self, idea: dict[str, Any], ids: dict[str, str]) -> dict[str, Any]:
        """Id and link of the recipe behind a planned or week idea, found by its (plain) title."""
        recipe_id = ids.get(idea["title"].lower()) if idea["source"] in ("planned", "week") else None
        return {"recipe_id": recipe_id, "recipe_url": self.recipe_url(recipe_id)} if recipe_id else {}

    async def async_suggest_meal(self, meal: str, count: int) -> dict[str, Any]:
        """Ideas for lunch, dinner or (outside both windows) a snack, whatever the entries say."""
        resolved = mealideas.meal_at(dt_util.now()) if meal == "auto" else meal
        status = await self.async_status()
        ideas = await self._meal_ideas(status, resolved, compute=True, force=True, count=count)
        shown = (ideas or [])[:count]
        return {"meal": resolved, "meal_ideas": shown, "speech": mealideas.speech(resolved, shown)}

    def _meal_context(self, now: datetime) -> str:
        meal = mealideas.meal_at(now)
        return mealideas.context_text(meal, self._cached_meal(day_of(now), meal) or [])

    # --- takeout ----------------------------------------------------------

    def _eating_out_used(self, day: date, exclude: str | None = None) -> int:
        """The takeout meals of the Monday-to-Sunday tracker week of a day; the entries of one meal count once."""
        monday = day - timedelta(days=day.weekday())
        entries = self.store.entries_between(day_bounds(monday)[0], day_bounds(monday + timedelta(days=7))[0])
        return len({e.get("meal_id") or e["id"] for e in entries if e.get("eating_out") and e["id"] != exclude})

    def _eating_out_left(self, used: int) -> int:
        return max(0, self._conf.get(CONF_EATING_OUT_PER_WEEK, DEFAULT_EATING_OUT_PER_WEEK) - used)

    def _last_takeout(self, entry: dict[str, Any]) -> bool:
        """Whether this entry started the last takeout meal of the week; never for a week without takeout."""
        if not entry.get("eating_out") or self._conf.get(CONF_EATING_OUT_PER_WEEK, DEFAULT_EATING_OUT_PER_WEEK) < 1:
            return False
        day = day_of(_ts(entry))
        before = self._eating_out_used(day, exclude=entry["id"])
        return self._eating_out_left(before) == 1 and self._eating_out_used(day) == before + 1

    def _keys(self) -> str:
        """The known food keys for the estimate prompt."""
        return foodkeys.prompt_text(self.store.foods, self.store.entries)

    async def _recompute_meals(self, days: set[date]) -> None:
        """Assign meal ids again for whole tracker days."""
        for day in days:
            day_entries = self.store.entries_between(*day_bounds(day))
            assigned = meals.assign(day_entries)
            for entry in day_entries:
                entry["meal_id"] = assigned[entry["id"]]
        await self.store.async_save()

    def _schedule_macros(self) -> None:
        """Estimate missing macros shortly after the last change, so a burst of logs costs one AI call."""
        if self._macro_timer:
            self._macro_timer()

        async def run(_now: datetime) -> None:
            self._macro_timer = None
            today = day_of(dt_util.now())
            try:
                await self.async_fill_macros(today - timedelta(days=1), today)
            except HomeAssistantError as err:
                _LOGGER.warning("Macro estimate failed: %s", err)

        self._macro_timer = async_call_later(self.hass, MACRO_DELAY_S, run)

    async def _estimate_macros_for_reply(self) -> None:
        """Fill macros before the reply, so the card shows them. A failure leaves it to the timer."""
        today = day_of(dt_util.now())
        try:
            await self.async_fill_macros(today, today)
        except HomeAssistantError as err:
            _LOGGER.warning("Macro estimate for the reply failed: %s", err)

    def cancel_macros(self) -> None:
        if self._macro_timer:
            self._macro_timer()
            self._macro_timer = None

    async def async_fill_macros(self, first: date, last: date) -> int:
        """Give the entries of the days a macro set: zero for water, one AI call for the rest."""
        async with self._macro_lock:
            entries = self.store.entries_between(day_bounds(first)[0], day_bounds(last)[1])
            zero = [e for e in entries if macros.zero_macros(e)]
            todo = [e for e in entries if macros.needs_estimate(e)][:MACRO_BATCH]
            for entry in zero:
                await self.store.async_update_entry(entry["id"], {k: 0.0 for k in macros.KEYS})
            filled = len(zero)
            if todo:
                lines = [
                    f"{i}|{e['amount']:g} {e['unit']} {e['food']}|{e['kcal']} kcal"
                    + (f"|protein {e['protein_g']:g} g known" if e.get("protein_g") is not None else "")
                    for i, e in enumerate(todo)
                ]
                answer = await self._ai.async_estimate_macros(lines)
                for i, entry in enumerate(todo):
                    if i not in answer:
                        continue
                    protein, carbs, fat = answer[i]
                    if entry.get("protein_g") is not None:
                        protein = entry["protein_g"]
                    await self.store.async_update_entry(
                        entry["id"], {"protein_g": protein, "carbs_g": carbs, "fat_g": fat}
                    )
                    filled += 1
            if filled:
                await self._changed()
            return filled

    async def async_macros(self, start: date | None, end: date | None, fill: bool = True) -> dict[str, Any]:
        """Macro split per day and for the range; missing estimates are made first."""
        today = day_of(dt_util.now())
        first, last = start or today, end or start or today
        if first > last:
            raise ServiceValidationError("start is after end")
        if last - first > timedelta(days=MACRO_MAX_DAYS):
            raise ServiceValidationError(f"The range is longer than {MACRO_MAX_DAYS} days")
        if fill:
            while await self.async_fill_macros(first, last) >= MACRO_BATCH:
                pass
        days = {}
        for n in range((last - first).days + 1):
            day = first + timedelta(days=n)
            entries = self.store.entries_between(*day_bounds(day))
            if entries:
                days[day.isoformat()] = macros.split(entries)
        total = macros.split(self.store.entries_between(day_bounds(first)[0], day_bounds(last)[1]))
        label = first.isoformat() if first == last else f"{first.isoformat()} to {last.isoformat()}"
        return {"start": first.isoformat(), "end": last.isoformat(), "days": days, "total": total,
                "speech": macros.speech(label, total)}

    def _range(self, start: date | None, end: date | None) -> tuple[date, date]:
        """A date range for questions; default the last 30 tracker days."""
        end = end or day_of(dt_util.now())
        start = start or end - timedelta(days=29)
        if start > end:
            raise ServiceValidationError("start is after end")
        return start, end

    def query(self, start: date | None, end: date | None, **options: Any) -> dict[str, Any]:
        """Grouped numbers over the entries."""
        first, last = self._range(start, end)
        return query.run(self.store.entries, start=first, end=last, **options)

    def food_report(self, food_key: str, start: date | None, end: date | None) -> dict[str, Any]:
        """Counts, times, recent entries and companions of one food."""
        first, last = self._range(start, end)
        return query.food_report(self.store.entries, foodkeys.clean_key(food_key), first, last)

    async def async_merge_foods(self, source: str, target: str) -> dict[str, Any]:
        """Give every entry of the source key the target key and move the aliases."""
        source, target = foodkeys.clean_key(source), foodkeys.clean_key(target)
        if not source or not target or source == target:
            raise ServiceValidationError("Give two different food keys")
        if not self._key_exists(source):
            raise ServiceValidationError(f"Unknown food key {source}")
        moved = self._rekey(source, target)
        await self.store.async_save()
        await self._changed()
        return {"key": target, "entries": moved}

    async def async_rename_food(self, key: str, new_key: str) -> dict[str, Any]:
        """Rename a food key; the old key stays as an alias."""
        key, new_key = foodkeys.clean_key(key), foodkeys.clean_key(new_key)
        if not new_key or new_key == key:
            raise ServiceValidationError("Give a new food key")
        if not self._key_exists(key):
            raise ServiceValidationError(f"Unknown food key {key}")
        if self._key_exists(new_key):
            raise ServiceValidationError(f"{new_key} exists; use merge_foods")
        moved = self._rekey(key, new_key)
        await self.store.async_save()
        await self._changed()
        return {"key": new_key, "entries": moved}

    def _key_exists(self, key: str) -> bool:
        return key in self.store.foods or any(e.get("food_key") == key for e in self.store.entries)

    def _rekey(self, source: str, target: str) -> int:
        moved = 0
        for entry in self.store.entries:
            if entry.get("food_key") == source:
                entry["food_key"] = target
                moved += 1
        old = self.store.foods.pop(source, {"aliases": []})
        item = self.store.foods.setdefault(target, {"aliases": []})
        if customfoods.is_custom(old) and not customfoods.is_custom(item):
            item.update({k: v for k, v in old.items() if k != "aliases"})
        aliases = [a for a in [source, *old["aliases"], *item["aliases"]] if a != target]
        item["aliases"] = list(dict.fromkeys(aliases))[: foodkeys.ALIASES_MAX]
        return moved

    def containers(self) -> dict[str, dict[str, Any]]:
        """Known container sizes: what Mario set, else what was learned."""
        return boxes.profile(
            self.store.container_settings, self.store.entries, self.store.corrections
        )

    def list_corrections(self) -> dict[str, Any]:
        """The kept corrections, newest first, with the index forget_correction takes."""
        items = [
            {
                "index": i, "ts": c["ts"], "kind": c.get("kind", "correction"), "proposed": c["proposed"],
                "confirmed": c["confirmed"], "vessel_id": c.get("vessel_id"),
            }
            for i, c in enumerate(self.store.corrections)
        ]
        return {"corrections": items[::-1]}

    async def async_forget_correction(self, index: int | None, ts: str | None) -> dict[str, Any]:
        """Remove a wrong sample by list index or by timestamp."""
        if (index is None) == (ts is None):
            raise ServiceValidationError("Give either index or ts")
        corrections = self.store.corrections
        if index is not None:
            found = {index} if 0 <= index < len(corrections) else set()
        else:
            found = {i for i, c in enumerate(corrections) if c["ts"] == ts}
        if not found:
            raise ServiceValidationError("No such correction")
        await self.store.async_remove_corrections(found)
        await self._changed()
        return {"removed": len(found)}

    async def async_set_container(
        self, container: str, ml: int | None, factor: float | None, reset: bool | str
    ) -> dict[str, Any]:
        """Set or reset the size of a container; reset "learned" drops its learned samples."""
        if reset == "learned":
            settings = {k: dict(v) for k, v in self.store.container_settings.items()}
            settings.setdefault(container, {})["since"] = dt_util.now().isoformat()
            await self.store.async_set_container_settings(settings)
            await self._changed()
            return {"containers": self.containers()}
        if not reset and ml is None and factor is None:
            raise ServiceValidationError("Give ml, factor or reset")
        if ml is not None and container not in boxes.DRINK_CONTAINERS:
            raise ServiceValidationError(f"A {container} has no volume; give a factor")
        if factor is not None and container not in boxes.FOOD_CONTAINERS:
            raise ServiceValidationError(f"A {container} has no portion factor; give ml")
        settings = {k: dict(v) for k, v in self.store.container_settings.items()}
        if reset:
            kept = {k: v for k, v in settings.get(container, {}).items() if k == "since"}
            settings.pop(container, None)
            if kept:
                settings[container] = kept
        else:
            item = settings.setdefault(container, {})
            if ml is not None:
                item["ml"] = ml
            if factor is not None:
                item["factor"] = factor
        await self.store.async_set_container_settings(settings)
        await self._changed()
        return {"containers": self.containers()}

    def _known_for(self, vessel_id: str | None) -> dict[str, dict[str, Any]]:
        """Container sizes where the vessel's own volume replaces its type's."""
        known = self.containers()
        vessel = self._vessel(vessel_id)
        if vessel:
            ml = registry.pick_ml(vessel, known, vessel["type"])
            if ml:
                known = {**known, vessel["type"]: {**known.get(vessel["type"], {}), "ml": ml}}
        return known

    def _container_water(self, unit: str, amount: float, water_ml: int, vessel_id: str | None = None) -> int:
        """The AI's drink water replaced by the known size of its vessel or container."""
        if water_ml <= 0:
            return water_ml
        return boxes.container_ml(self._known_for(vessel_id), unit, amount) or water_ml

    # --- vessels -------------------------------------------------------

    def _vessel(self, vessel_id: str | None) -> dict[str, Any] | None:
        """A registry record with its values, or None."""
        record = self.store.vessels.get(vessel_id or "")
        if record is None:
            return None
        return registry.describe(record, self.store.entries, self.store.corrections)

    def _known_vessel(self, ref: str) -> dict[str, Any]:
        """A registry record by id or by name."""
        record = self.store.vessels.get(registry.find(self.store.vessels, ref) or "")
        if record is None:
            raise ServiceValidationError(f"Unknown vessel {ref}")
        return record

    async def async_add_vessel(
        self, name: str, vessel_type: str, volume_ml: int | None, photo: str | None
    ) -> dict[str, Any]:
        """Define a vessel by its everyday name, with its size and optionally a photo."""
        if registry.find(self.store.vessels, name):
            raise ServiceValidationError(f"A vessel named {name} already exists. Use set_vessel to change it")
        now = dt_util.now().isoformat()
        record = registry.create(vessel_type, name, now, self._media_id(photo) if photo else "")
        record["seen_count"] = 0
        record["photos"] = [photo_id for photo_id in record["photos"] if photo_id]
        record["name"] = name.strip()
        if volume_ml:
            record["set"] = {"volume_ml": volume_ml}
        self.store.vessels[record["id"]] = record
        await self.store.async_save()
        await self._changed()
        return {"vessel": self._vessel(record["id"])}

    async def _see_vessel(self, result: dict[str, Any], photo: str) -> str | None:
        """Note the vessel on a photo; a new one only when the AI is sure enough."""
        now = dt_util.now().isoformat()
        known = self.store.vessels.get(result["vessel_id"] or "")
        if known is not None:
            registry.touch(known, now, photo)
            vessel_id: str | None = known["id"]
        elif result["new_vessel"] and result["confidence"] in registry.CREATE_CONFIDENCE:
            new = registry.create(
                result["new_vessel"]["type"], result["new_vessel"]["description"], now, photo
            )
            self.store.vessels[new["id"]] = new
            vessel_id = new["id"]
        else:
            return None
        await self.store.async_save()
        return vessel_id

    # --- custom foods --------------------------------------------------

    def list_foods(self) -> dict[str, Any]:
        """The custom foods with their values."""
        items = customfoods.customs(self.store.foods)
        return {"foods": [customfoods.view(k, items[k]) for k in sorted(items)]}

    def _custom(self, key: str) -> dict[str, Any]:
        record = self.store.foods.get(foodkeys.clean_key(key))
        if not customfoods.is_custom(record):
            raise ServiceValidationError(f"Unknown custom food {key}")
        assert record is not None
        return record

    async def async_save_food(self, data: dict[str, Any]) -> dict[str, Any]:
        """Create or update a custom food or composite; what is not given stays as it was."""
        name = data["name"].strip()
        components = data.get("components")
        if not components and "per_100" not in data:
            raise ServiceValidationError("Give per_100 values or components")
        foods = self.store.foods
        key = foodkeys.clean_key(data["key"]) if data.get("key") else foodkeys.resolve(None, name, foods)
        prepared = await self._components(key, components, data.get("refresh", False)) if components else None
        now = dt_util.now().isoformat()
        record = foods.setdefault(key, {"aliases": []})
        record.setdefault("created", now)
        record["name"] = name
        record["aliases"] = self._aliases(key, data.get("aliases") or record["aliases"], name)
        for field in ("basis", "serving", "label_photo", "ref_photos", "visual_description", "source"):
            if field in data:
                record[field] = data[field]
        for field, default in (("basis", "g"), ("serving", None), ("label_photo", None), ("ref_photos", []), ("visual_description", None), ("source", {"type": "label"})):
            record.setdefault(field, default)
        if prepared is not None:
            record.update(components=prepared, total=data.get("total"), source={"type": "composite"})
            record.pop("per_100", None)
        else:
            record["per_100"] = customfoods.full_per_100(data["per_100"])
            for field in ("components", "per_serving", "total", "weight"):
                record.pop(field, None)
        record["updated"] = now
        customfoods.recompute(foods)
        await self.store.async_save()
        await self._changed()
        return {"food": customfoods.view(key, record)}

    async def _components(self, key: str, components: list[dict[str, Any]], refresh: bool) -> list[dict[str, Any]]:
        """Validated components; database values are cached on them and fetched again on refresh."""
        old = {c["ref"]: c for c in self.store.foods.get(key, {}).get("components", [])}
        prepared = []
        for item in components:
            comp = {"ref_type": item["ref_type"], "ref": item["ref"].strip(), "amount": item["amount"], "unit": item["unit"]}
            if item["ref_type"] == "custom":
                ref = foodkeys.clean_key(comp["ref"])
                if ref == key or customfoods.reaches(self.store.foods, ref, key):
                    raise ServiceValidationError("A composite can't contain itself, directly or indirectly")
                if not customfoods.is_custom(self.store.foods.get(ref)):
                    raise ServiceValidationError(f"Unknown custom food {item['ref']}")
                comp.update(ref=ref, name=item.get("name") or self.store.foods[ref]["name"])
            else:
                cached = old.get(comp["ref"])
                if cached and cached.get("per_100") and not refresh:
                    comp.update({k: cached[k] for k in ("per_100", "serving_g", "basis")})
                    comp["name"] = item.get("name") or cached["name"]
                else:
                    product = await self._off_product(comp["ref"], refresh)
                    comp.update(
                        per_100=customfoods.full_per_100(product["per_100"]), serving_g=product["serving_g"],
                        basis="ml" if product["liquid"] else "g", name=item.get("name") or product["name"],
                    )
            prepared.append(comp)
        try:
            customfoods.composite_values(prepared, {**self.store.foods, key: {}})
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        return prepared

    async def _off_product(self, code: str, refresh: bool = False) -> dict[str, Any]:
        """An Open Food Facts product with its values, from the cache unless refreshed."""
        product = None if refresh else self.store.get_product(code)
        if product is None or "per_100" not in product:
            try:
                product = await async_fetch(self.hass, code)
            except OffError as err:
                raise ServiceValidationError(f"Open Food Facts: {err}") from err
            if product["kcal_100g"] is not None:
                await self.store.async_set_product(code, product)
        if product["kcal_100g"] is None:
            raise ServiceValidationError("Open Food Facts: no energy values")
        return product

    async def async_off_draft(self, code: str) -> dict[str, Any]:
        """A draft custom food from a database product; nothing is stored."""
        product = await self._off_product(code)
        basis = "ml" if product["liquid"] else "g"
        serving = {"amount": product["serving_g"], "unit": basis} if product["serving_g"] else None
        return {"draft": {
            "name": product["name"], "per_100": customfoods.full_per_100(product["per_100"]), "basis": basis,
            "serving": serving, "visual_description": None, "label_photo": None, "ref_photos": [],
            "source": {"type": "off", "code": code},
        }}

    @staticmethod
    def _aliases(key: str, aliases: list[str], name: str | None) -> list[str]:
        cleaned = [foodkeys.clean_key(a) for a in [*aliases, *([name] if name else [])]]
        return list(dict.fromkeys(a for a in cleaned if a and a != key))[: foodkeys.ALIASES_MAX]

    async def async_update_food(self, key: str, changes: dict[str, Any]) -> dict[str, Any]:
        """Change some fields of a custom food; a composite's totals come from its components."""
        record = self._custom(key)
        key = foodkeys.clean_key(key)
        if record.get("components") and ("per_100" in changes or "serving" in changes):
            raise ServiceValidationError("The values of a composite come from its components")
        if "aliases" in changes:
            record["aliases"] = self._aliases(key, changes["aliases"], None)
        elif "name" in changes:
            record["aliases"] = self._aliases(key, record["aliases"], changes["name"])
        for field in ("name", "basis", "serving", "visual_description", "label_photo", "ref_photos"):
            if field in changes:
                record[field] = changes[field]
        if "per_100" in changes:
            record["per_100"] = customfoods.full_per_100({**record["per_100"], **changes["per_100"]})
        record["updated"] = dt_util.now().isoformat()
        customfoods.recompute(self.store.foods)
        await self.store.async_save()
        await self._changed()
        return {"food": customfoods.view(key, record)}

    async def async_delete_food(self, key: str) -> dict[str, Any]:
        """Forget the values of a custom food unless a composite uses it; entries keep theirs."""
        record = self._custom(key)
        key = foodkeys.clean_key(key)
        used = [
            item["name"] for item in customfoods.customs(self.store.foods).values()
            if any(c["ref_type"] == "custom" and c["ref"] == key for c in item.get("components", []))
        ]
        if used:
            raise ServiceValidationError(f"{record['name']} is used in: {', '.join(used)}")
        self.store.foods[key] = {"aliases": record["aliases"]}
        await self.store.async_save()
        await self._changed()
        return {"deleted": key}

    async def async_read_label(self, label_id: str, prepared_id: str | None) -> dict[str, Any]:
        """A draft custom food from a label photo (and a photo of the prepared food); nothing is stored."""
        draft = await self._ai.async_read_label(label_id, prepared_id)
        return {**draft, "label_photo": label_id, "ref_photos": [prepared_id] if prepared_id else [], "source": {"type": "label"}}

    # --- standard meals ------------------------------------------------

    def list_meals(self) -> dict[str, Any]:
        meals = self.store.standard_meals
        return {"meals": [standard_meals.view(k, meals[k]) for k in sorted(meals)]}

    def _meal(self, name: str) -> tuple[str, dict[str, Any]]:
        key = standard_meals.find(name, self.store.standard_meals)
        if key is None:
            raise ServiceValidationError(f"Unknown standard meal {name}")
        return key, self.store.standard_meals[key]

    async def async_save_meal(self, data: dict[str, Any]) -> dict[str, Any]:
        """Create or update a standard meal; what is not given stays as it was."""
        name = data["name"].strip()
        meals = self.store.standard_meals
        key = foodkeys.clean_key(data["key"]) if data.get("key") else standard_meals.find(name, meals) or foodkeys.clean_key(name)
        if "items" not in data and key not in meals:
            raise ServiceValidationError("Give the items of the meal")
        record = meals.setdefault(key, {"created": dt_util.now().isoformat()})
        record["name"] = name
        for field in ("aliases", "visual_description"):
            if field in data:
                record[field] = data[field]
        record.setdefault("aliases", [])
        record.setdefault("visual_description", None)
        if "items" in data:
            record["items"] = standard_meals.clean_items(data["items"])
        record["updated"] = dt_util.now().isoformat()
        await self.store.async_save()
        await self._changed()
        return {"meal": standard_meals.view(key, record)}

    async def async_rename_meal(self, name: str, new_name: str) -> dict[str, Any]:
        """Change the display name; the old name stays as an alias and the key stays."""
        key, meal = self._meal(name)
        new_name = new_name.strip()
        other = standard_meals.find(new_name, {k: v for k, v in self.store.standard_meals.items() if k != key})
        if other:
            raise ServiceValidationError(f"{new_name} is already the standard meal {other}")
        meal["aliases"] = [a for a in dict.fromkeys([*meal["aliases"], meal["name"]]) if foodkeys.clean_key(a) != foodkeys.clean_key(new_name)]
        meal["name"] = new_name
        meal["updated"] = dt_util.now().isoformat()
        await self.store.async_save()
        await self._changed()
        return {"meal": standard_meals.view(key, meal)}

    async def async_delete_meal(self, name: str) -> dict[str, Any]:
        key, _ = self._meal(name)
        del self.store.standard_meals[key]
        await self.store.async_save()
        await self._changed()
        return {"deleted": key}

    async def async_log_meal(
        self, name: str, when: datetime | None, scale: float, source: str
    ) -> dict[str, Any]:
        """Log every item of a standard meal; values from the first estimate are kept for next time."""
        key, meal = self._meal(name)
        when = when or dt_util.now()
        entries: list[dict[str, Any]] = []
        reply: dict[str, Any] = {}
        for item in meal["items"]:
            fixed = item.get("kcal") is not None
            reply = await self.async_log(
                food=item["food"], amount=round(item["amount"] * scale, 2), unit=item["unit"], when=when,
                source=source, note=f"standard meal: {meal['name']}",
                kcal=round(item["kcal"] * scale) if fixed else None,
                color=item.get("color") if fixed else None,
                water_ml=round(item.get("water_ml", 0) * scale) if fixed else None,
            )
            entry = reply["entry"]
            entries.append(entry)
            if fixed:
                if item.get("protein_g") is not None:
                    await self.store.async_update_entry(entry["id"], {"protein_g": round(item["protein_g"] * scale, 1)})
            elif not customfoods.find(item["food"], None, self.store.foods):
                item.update(
                    kcal=round(entry["kcal"] / scale), color=entry["color"], water_ml=round(entry["water_ml"] / scale),
                    **({"protein_g": round(entry["protein_g"] / scale, 1)} if entry.get("protein_g") is not None else {}),
                )
        await self.store.async_save()
        status = await self.async_status()
        kcal = sum(e["kcal"] for e in entries)
        water = sum(e["water_ml"] for e in entries)
        return {
            "meal": key,
            "entries": entries,
            "kcal": kcal,
            "water_ml": water,
            "today": status,
            "speech": feedback.meal_speech(meal["name"], len(entries), kcal, water, status),
        }

    def list_vessels(self) -> dict[str, Any]:
        """The registry with learned values and sample counts, most seen first."""
        items = [self._vessel(v) for v in self.store.vessels]
        ranked = sorted(
            (i for i in items if i), key=lambda i: (i["seen_count"], i["last_seen"]), reverse=True
        )
        return {"vessels": ranked}

    async def async_set_vessel(
        self, vessel_id: str, values: dict[str, Any], reset: list[str]
    ) -> dict[str, Any]:
        """Set or reset the name and the sizes of a vessel."""
        record = self._known_vessel(vessel_id)
        vessel_id = record["id"]
        if not values and not reset:
            raise ServiceValidationError("Give a value to set or a field to reset")
        explicit = record.setdefault("set", {})
        for field in reset:
            if field == "name":
                record.pop("name", None)
            else:
                explicit.pop(field, None)
        for field, value in values.items():
            if field == "name":
                record["name"] = value
            else:
                explicit[field] = value
        await self.store.async_save()
        await self._changed()
        return {"vessel": self._vessel(vessel_id)}

    async def async_merge_vessels(self, source_id: str, target_id: str) -> dict[str, Any]:
        """Move everything of the source vessel to the target and drop the source."""
        if source_id == target_id:
            raise ServiceValidationError("Source and target are the same vessel")
        source, target = self._known_vessel(source_id), self._known_vessel(target_id)
        registry.merge(source, target)
        del self.store.vessels[source_id]
        for item in [*self.store.entries, *self.store.corrections, *self.store.pending()]:
            if item.get("vessel_id") == source_id:
                item["vessel_id"] = target_id
        await self.store.async_save()
        await self._changed()
        return {"vessel": self._vessel(target_id)}

    # --- logging -------------------------------------------------------

    async def async_search_food(self, query: str, limit: int = 6) -> dict[str, Any]:
        """Open Food Facts candidates for a text query; never raises."""
        limit = min(limit, SEARCH_LIMIT_MAX)
        key = (" ".join(query.lower().split()), limit)
        cached = self._searches.get(key)
        if cached and monotonic() - cached[0] < SEARCH_CACHE_SECONDS:
            return {"candidates": cached[1]}
        try:
            candidates = await async_search(self.hass, " ".join(query.split()), limit)
        except OffError as err:
            return {"candidates": [], "error": f"Open Food Facts: {err}"}
        self._searches[key] = (monotonic(), candidates)
        return {"candidates": candidates}

    async def _barcode(
        self, barcode: str, amount: float, unit: str
    ) -> tuple[dict[str, Any] | None, str, str | None]:
        """Open Food Facts values (kcal, color), the product name, and why they are missing."""
        product = self.store.get_product(barcode)
        if product is None:
            try:
                product = await async_fetch(self.hass, barcode)
            except OffError as err:
                return None, "", f"Open Food Facts: {err}"
            if product["kcal_100g"] is not None:
                await self.store.async_set_product(barcode, product)
        name = product["name"]
        kcal_100g = product["kcal_100g"]
        if kcal_100g is None:
            return None, name, "Open Food Facts: no energy values"
        unit_key = unit.strip().lower()
        if unit_key in ("g", "ml"):
            grams = amount
        elif unit_key in PORTION_UNITS:
            if not product["serving_g"]:
                product["serving_g"] = await self._ai.async_portion_grams(name or barcode)
                await self.store.async_set_product(barcode, product)
            grams = amount * product["serving_g"]
        elif unit_key == "pack" and product["pack"]:
            grams = amount * product["pack"]
        else:
            reason = "no pack size" if unit_key == "pack" else f"unit '{unit}' not supported"
            return None, name, f"Open Food Facts: {reason}"
        liquid = unit_key == "ml" or product["liquid"]
        resolves_ml = unit_key == "ml" or (liquid and unit_key in PORTION_UNITS | {"pack"})
        values = {
            "kcal": round(grams * kcal_100g / 100),
            "color": density_color(kcal_100g, liquid),
            "water_ml": round(grams) if product.get("beverage") and resolves_ml else 0,
        }
        return values, name, None

    async def async_log(
        self,
        *,
        food: str | None = None,
        code: str | None = None,
        amount: float = 1,
        unit: str = "portion",
        kcal: int | None = None,
        color: str | None = None,
        when: datetime | None = None,
        source: str = "manual",
        note: str | None = None,
        water_ml: int | None = None,
        vessel_id: str | None = None,
        eating_out: bool | None = None,
        vessel: str | None = None,
    ) -> dict[str, Any]:
        """Log food, estimating what is missing; eating_out from the estimate when not given."""
        if vessel_id or vessel:
            known = self._known_vessel(vessel_id or vessel or "")
            vessel_id = known["id"]
            if unit == DEFAULT_UNIT:
                unit = known["type"]
        recipe_id = confidence = source_db = ai_key = None
        ai_swap = ""
        explicit_water = water_ml is not None
        plain = None if code else plain_water_ml(food or "", amount, unit, self._known_for(vessel_id))
        if plain is not None:
            # Plain water needs no estimate.
            kcal = 0 if kcal is None else kcal
            color = color or "green"
            water_ml = plain if water_ml is None else water_ml
        if code:
            off, name, off_note = await self._barcode(code, amount, unit)
            if not food and not name and not off:
                raise ServiceValidationError(f"{off_note}. Send a food name as well.")
            food = food or name or f"product {code}"
            note = "; ".join(filter(None, [note, off_note])) or None
            if off:
                kcal = kcal if kcal is not None else off["kcal"]
                color = color or off["color"]
                confidence, source_db = "high", SOURCE_DB
                if water_ml is None:
                    water_ml = off["water_ml"]
        custom = await self._custom_values(food, amount, unit, vessel_id) if kcal is None and not code and food else None
        protein: float | None = None
        extra: dict[str, Any] = {}
        if custom:
            kcal, protein, confidence, ai_key = custom["kcal"], custom["protein_g"], "high", custom["key"]
            extra = {"carbs_g": custom["carbs_g"], "fat_g": custom["fat_g"]}
            color = color or custom["color"]
            if water_ml is None and custom["record"].get("basis") == "ml" and "per_100" in custom["record"]:
                water_ml = round(custom["q"])
        elif kcal is None:
            candidates = [e["recipe"] for e in await self._recipe_pool()]
            recipe = await self._recipes.async_match(food, candidates)
            serving = (await self._nutrition(recipe))[0] if recipe else None
            if recipe and serving:
                servings = self._servings_of(amount, unit)
                if servings is not None:
                    kcal, confidence = round(serving["kcal_per_serving"] * servings), "medium"
                    protein = _protein(serving, servings)
                    extra = {"carbs_g": _grams(serving, "carbs_g", servings), "fat_g": _grams(serving, "fat_g", servings)}
                else:
                    portion = await self._ai.async_estimate_portion(
                        food, amount, unit, serving["kcal_per_serving"],
                        self._recipe_history(recipe["id"]),
                    )
                    kcal, confidence = portion["kcal"], portion["confidence"]
                color = color or serving["color"]
                recipe_id = recipe["id"]
            else:
                estimate = await self._ai.async_estimate(
                    food, amount, unit, self._similar_history(food), self._about(dt_util.now()),
                    self._keys(), await self._stock_prior(day_of(dt_util.now())),
                )
                kcal, confidence = estimate["kcal"], estimate["confidence"]
                color = color or estimate["color"]
                ai_swap = estimate["lighter_swap"]
                ai_key = estimate["food_key"]
                if eating_out is None:
                    eating_out = estimate["eating_out"]
                if unit == DEFAULT_UNIT and estimate["unit"]:
                    unit = estimate["unit"]
                if water_ml is None:
                    water_ml = self._container_water(unit, amount, estimate["water_ml"], vessel_id)
        elif color is None:
            color = await self._ai.async_color(food)
        if not explicit_water and not code and water_ml is None and kcal <= LOW_KCAL_DRINK:
            # A small drink in a glass or cup of known size needs no estimate.
            if boxes.canonical_unit(unit) in NO_AI_DRINKS:
                water_ml = boxes.container_ml(self._known_for(vessel_id), unit, amount)

        _check_water(water_ml or 0)
        entry = make_entry(
            food=food, amount=amount, unit=unit, kcal=kcal, color=color, source=source,
            ts=when, recipe_id=recipe_id, confidence=confidence, note=note,
            barcode=code, source_db=source_db, water_ml=water_ml or 0, vessel_id=vessel_id,
            food_key=foodkeys.resolve(ai_key, food or "", self.store.foods), protein_g=protein,
            eating_out=bool(eating_out),
        )
        entry.update({k: v for k, v in extra.items() if v is not None})
        if plain is not None and kcal == 0:
            entry.update(protein_g=0.0, carbs_g=0.0, fat_g=0.0)
        return await self._store_and_reply(entry, ai_swap)

    async def _custom_values(
        self, food: str, amount: float, unit: str, vessel_id: str | None, media_ids: tuple[str, ...] = ()
    ) -> dict[str, Any] | None:
        """The label values of a custom food for an amount; None for any other food."""
        key = customfoods.find(food, None, self.store.foods)
        return await self._custom_amount(key, food, amount, unit, vessel_id, media_ids) if key else None

    async def _custom_amount(
        self, key: str, food: str, amount: float, unit: str, vessel_id: str | None,
        media_ids: tuple[str, ...] = (), q: float | None = None,
    ) -> dict[str, Any]:
        record = self.store.foods[key]
        if q is None:
            q = customfoods.quantity(record, amount, unit, self._known_for(vessel_id))
        if q is None and "per_100" in record:
            q = await self._ai.async_estimate_amount(food, amount, unit, record.get("basis", "g"), media_ids)
        elif q is None:
            q = await self._ai.async_estimate_servings(food, amount, unit, media_ids)
        values = customfoods.nutrition(record, q)
        kcal = values["kcal"]
        if "per_100" in record:
            density: float | None = kcal * 100 / q if q else kcal
        else:
            density = record["per_serving"]["kcal"] * 100 / record["weight"] if record.get("weight") else None
        color = density_color(density, record.get("basis") == "ml") if density is not None else "yellow"
        return {"key": key, "record": record, "q": q, "color": color, **values}

    async def async_log_photo(
        self,
        before: str,
        after: str | None,
        note: str | None,
        source: str,
        confirm: bool = False,
        auto: bool = False,
    ) -> dict[str, Any]:
        """Propose a meal from a before photo and an optional after photo; log it with confirm.

        The reply has a status: logged, confirm (ask to log), ask (ask what it is, auto only) or done (no food in the photo, nothing logged).
        """
        before_id = self._media_id(before)
        after_id = self._media_id(after) if after else None
        cached = {rid: r["title"] for rid, r in self.store.recipes.items()}
        pool = await self._recipe_pool()
        today_title = self._recipes.today_title()
        priority, titles = title_groups(
            ([today_title] if today_title else []) + [e["title"] for e in pool], self.store.entries, cached
        )
        result = await self._ai.async_analyse_photo(
            before_id, after_id, titles, note, self._about(dt_util.now()),
            registry.prompt_text(self.store.vessels), self._keys(),
            "\n".join(filter(None, [customfoods.prompt_text(self.store.foods), standard_meals.prompt_text(self.store.standard_meals)])), priority, await self._stock_prior(day_of(dt_util.now())),
        )
        vessel_id = await self._see_vessel(result, before_id)
        meal_key = (result["food_key"] or "").removeprefix("meal:") if (result["food_key"] or "").startswith("meal:") else None
        if meal_key in self.store.standard_meals and result["scene"] not in ("empty_vessel_on_scale", "food_on_scale"):
            meal = self.store.standard_meals[meal_key]
            if confirm or (auto and result["confidence"] == "high"):
                return {**await self.async_log_meal(meal_key, None, 1, source), "status": "logged"}
            known = standard_meals.view(meal_key, meal)["kcal"]
            proposal = {
                "id": uuid.uuid4().hex, "ts": dt_util.now().isoformat(), "kind": "meal", "meal": meal_key,
                "food": meal["name"], "amount": 1.0, "unit": "meal", "kcal": known if known is not None else result["kcal"],
                "water_ml": 0, "source": source, "photos": [before_id],
            }
            await self.store.async_add_pending(proposal)
            await self._changed()
            speech = feedback.pending_question(proposal)
            return {"pending": self._with_url(proposal), "speech": speech, "status": "ask" if auto and result["confidence"] == "low" else "confirm"}
        scene, reading = result["scene"], result["scale_g"]
        if scene == "food" and result["kcal"] <= 0 and result["water_ml"] <= 0:
            # The model names a photo without food "No food visible" at 0 kcal; logging it was a bogus entry.
            return {"speech": "No food found in the photo. Nothing logged.", "status": "done"}
        if scene == "empty_vessel_on_scale" and reading:
            reply = await self._propose_vessel_weight(result, vessel_id, reading, before_id, note, source)
            return {**reply, "status": "confirm"}
        scale = self._scale_amount(result, vessel_id, reading) if scene == "food_on_scale" else None
        unit = result["unit"] or "plate"
        if unit == "plate" and result["water_ml"] > 0 and result["kcal"] <= LOW_KCAL_DRINK:
            unit = "glass"  # drinks never go on a plate
        amount = round(result["fraction"], 2)
        water_ml = self._container_water(unit, amount, result["water_ml"], vessel_id)
        kcal = result["kcal"]
        if scale:
            # The scale gives the amount; the AI only gives kcal per 100 g.
            unit, amount, kcal = "g", scale["grams"], scale["kcal"]
            water_ml = scale["grams"] if result["water_ml"] > 0 and result["kcal_per_100g"] <= 20 else 0
        food_key = foodkeys.resolve(result["food_key"], result["food"], self.store.foods)
        color, protein, link = result["color"], None, None
        if customfoods.is_custom(self.store.foods.get(food_key)):
            link = None if self.store.foods[food_key].get("ref_photos") else food_key
            custom = await self._custom_amount(
                food_key, result["food"], amount, unit, vessel_id, (before_id,),
                q=scale["grams"] if scale else None,
            )
            kcal, protein, color = custom["kcal"], custom["protein_g"], custom["color"]
            water_ml = round(custom["q"]) if custom["record"].get("basis") == "ml" and "per_100" in custom["record"] else 0
        _check_water(water_ml)
        hint = result["recipe_hint"]
        recipe = await self._recipes.async_match(hint, [e["recipe"] for e in pool]) if hint else None
        nutrition = (await self._nutrition(recipe, allow_ai=False))[0] if recipe else None
        servings = self._servings_of(amount, unit) if nutrition and not scale and protein is None else None
        if nutrition and servings is not None:
            kcal, color, protein = round(nutrition["kcal_per_serving"] * servings), nutrition["color"], _protein(nutrition, servings)
        entry = make_entry(
            food=result["food"], amount=amount, unit=unit,
            kcal=kcal, color=color, source=source,
            recipe_id=recipe["id"] if recipe else None, confidence=result["confidence"],
            note=note, photos=[before_id] + ([after_id] if after_id else []),
            water_ml=water_ml, vessel_id=vessel_id, food_key=food_key, protein_g=protein,
            eating_out=result["eating_out"],
        )
        uncertain_scale = bool(scale and scale["uncertain"])
        # A sure result is logged at once; a low one is never logged without a person.
        if confirm or (auto and result["confidence"] == "high" and not uncertain_scale):
            reply = await self._store_and_reply(entry, result["lighter_swap"])
            return {**await self._linked(reply, link, entry, result["visual"]), "status": "logged"}
        proposal = {**entry, "kind": "food", "lighter_swap": result["lighter_swap"], "link_food": link, "visual": result["visual"]}
        if scale:
            proposal["scale"] = {k: scale[k] for k in ("reading_g", "empty_g", "assumed", "uncertain", "dish")}
        await self.store.async_add_pending(proposal)
        await self._changed()
        if auto and result["confidence"] == "low":
            return {"pending": self._with_url(proposal), "speech": feedback.unsure_question(proposal), "status": "ask"}
        return {"pending": self._with_url(proposal), "speech": feedback.pending_question(proposal), "status": "confirm"}

    def _scale_amount(
        self, result: dict[str, Any], vessel_id: str | None, reading: float | None
    ) -> dict[str, Any] | None:
        """Grams of food and their kcal from a scale reading; None falls back to the estimate."""
        per100 = result["kcal_per_100g"]
        vessel = self._vessel(vessel_id)
        empty = vessel["empty_g"]["value"] if vessel and vessel["empty_g"] else None
        assumed = empty is None
        empty = result["empty_dish_g"] if assumed else empty
        if not reading or not per100 or empty is None or reading <= empty:
            return None
        grams = round(reading - empty)
        return {
            "grams": grams,
            "kcal": round(per100 * grams / 100),
            "reading_g": round(reading),
            "empty_g": round(empty),
            "assumed": assumed and empty > 0,  # no dish: nothing is assumed
            "uncertain": result["scale_uncertain"],
            "dish": vessel["type"] if vessel else "plate",
        }

    async def _propose_vessel_weight(
        self,
        result: dict[str, Any],
        vessel_id: str | None,
        reading: float,
        photo: str,
        note: str | None,
        source: str,
    ) -> dict[str, Any]:
        """Ask whether an empty dish's reading is its weight; nothing is saved before a yes."""
        vessel = self._vessel(vessel_id)
        if vessel:
            label = vessel["name"] or vessel["description"]
        elif result["new_vessel"]:
            label = result["new_vessel"]["description"]
        else:
            raise ServiceValidationError("I can't tell which dish is on the scale")
        grams = round(reading)
        proposal = {
            **make_entry(
                food=label, amount=grams, unit="g", kcal=0, color="green", source=source,
                confidence=result["confidence"], note=note, photos=[photo], vessel_id=vessel_id,
            ),
            "kind": "vessel_weight",
            "empty_g": grams,
            "new_vessel": None if vessel else result["new_vessel"],
            "lighter_swap": "",
        }
        await self.store.async_add_pending(proposal)
        await self._changed()
        return {"pending": proposal, "speech": feedback.pending_question(proposal)}

    async def _confirm_weight(self, proposal: dict[str, Any], fixes: dict[str, Any]) -> dict[str, Any]:
        """Save an empty dish's weight; a correction replaces the reading."""
        grams = proposal["empty_g"]
        if "amount" in fixes:
            factor = grams_per(str(fixes.get("unit", "g")))
            grams = round(float(fixes["amount"]) * factor)
        if grams <= 0:
            raise ServiceValidationError("The weight must be more than zero")
        record = self.store.vessels.get(proposal.get("vessel_id") or "")
        if record is None:
            new = proposal["new_vessel"]
            record = registry.create(new["type"], new["description"], dt_util.now().isoformat(), proposal["photos"][0])
            self.store.vessels[record["id"]] = record
        record.setdefault("set", {})["empty_g"] = grams
        await self.store.async_remove_pending(proposal["id"])  # saves the registry too
        await self._changed()
        vessel = self._vessel(record["id"])
        assert vessel is not None
        label = vessel["name"] or vessel["description"]
        return {"vessel": vessel, "speech": feedback.weight_saved(label, grams)}

    async def async_confirm_pending(
        self, pending_id: str | None, discard: bool, corrections: dict[str, Any]
    ) -> dict[str, Any]:
        """Log or discard a photo proposal, with optional corrections."""
        pending = self.store.pending()
        proposal = next(
            (p for p in pending if pending_id is None or p["id"] == pending_id), None
        )
        if proposal is None:
            raise ServiceValidationError("Nothing to confirm")
        if discard:
            await self.store.async_remove_pending(proposal["id"])
            await self._changed()
            return {"speech": feedback.DISCARDED}
        if proposal.get("kind") == "vessel_weight":
            return await self._confirm_weight(proposal, corrections)
        if proposal.get("kind") == "meal":
            await self.store.async_remove_pending(proposal["id"])
            return await self.async_log_meal(proposal["meal"], None, 1, proposal["source"])
        entry = {k: v for k, v in proposal.items() if k not in PROPOSAL_ONLY}
        ai_swap = await self._correct(entry, proposal["lighter_swap"], corrections)
        await self.store.async_remove_pending(proposal["id"])
        proposed, confirmed = _essentials(proposal), _essentials(entry)
        # A different food is a clarification of what he eats, not an estimation error.
        kind = "clarification" if entry.get("food_key") != proposal.get("food_key") else "correction"
        if proposed != confirmed:
            await self.store.async_add_correction(
                {
                    "ts": dt_util.now().isoformat(),
                    "proposed": proposed,
                    "confirmed": confirmed,
                    "vessel_id": proposal.get("vessel_id"),
                    "drink": proposal["water_ml"] > 0,
                    "kind": kind,
                }
            )
        link = proposal.get("link_food")
        if kind == "clarification" and customfoods.is_custom(self.store.foods.get(entry["food_key"])):
            link = entry["food_key"]  # "that's my ...": the photo shows that food
        reply = await self._store_and_reply(entry, ai_swap)
        return await self._linked(reply, link, entry, proposal.get("visual", ""))

    async def _linked(
        self, reply: dict[str, Any], key: str | None, entry: dict[str, Any], visual: str
    ) -> dict[str, Any]:
        """Remember the photo as a reference of the custom food (three at most) and say so."""
        record = self.store.foods.get(key or "")
        photos = record.setdefault("ref_photos", []) if record else []
        if not record or not entry["photos"] or entry["photos"][0] in photos or len(photos) >= 3:
            return reply
        photos.append(entry["photos"][0])
        if visual and not record.get("visual_description"):
            record["visual_description"] = visual
        record["updated"] = dt_util.now().isoformat()
        await self.store.async_save()
        await self._changed()
        return {**reply, "speech": f"{reply['speech']} Got it, I'll recognise {record['name']} from now on."}

    async def _correct(self, entry: dict[str, Any], ai_swap: str, fixes: dict[str, Any]) -> str:
        """Apply corrections to a proposal in place; returns the AI swap text to use.

        Amounts scale kcal and water only when the unit stays the same. A volume unit
        turns a drink's water into that volume; any other change is estimated again.
        """
        ai_key: str | None = None
        old_amount, old_unit = entry["amount"], entry["unit"].strip().lower()
        old_water, old_kcal = entry["water_ml"], entry["kcal"]
        food_changed = "food" in fixes and fixes["food"] != entry["food"]
        entry.update({k: fixes[k] for k in ("food", "unit", "color") if k in fixes})
        if "amount" in fixes:
            entry["amount"] = float(fixes["amount"])
        unit = entry["unit"].strip().lower()
        unit_changed = unit != old_unit
        volume = ML_PER_UNIT.get(unit)
        drink_volume = unit_changed and volume is not None and old_water > 0 and not food_changed
        custom = None
        if (food_changed or unit_changed) and "kcal" not in fixes:
            custom = await self._custom_values(
                entry["food"], entry["amount"], entry["unit"], entry.get("vessel_id"), tuple(entry["photos"][:1])
            )
        if custom:
            entry.update(
                kcal=custom["kcal"], protein_g=custom["protein_g"], carbs_g=custom["carbs_g"], fat_g=custom["fat_g"],
                color=fixes.get("color", custom["color"]), confidence="high",
            )
            entry["water_ml"] = round(custom["q"]) if custom["record"].get("basis") == "ml" and "per_100" in custom["record"] else 0
            entry["food_key"] = custom["key"]
            entry["recipe_id"] = None
        elif drink_volume:
            assert volume is not None
            new_ml = entry["amount"] * volume
            entry["water_ml"] = round(new_ml)
            entry["kcal"] = round(old_kcal * new_ml / old_water)
            _scale_protein(entry, new_ml / old_water)
        elif (food_changed or unit_changed) and "kcal" not in fixes:
            estimate = await self._ai.async_estimate(
                entry["food"], entry["amount"], entry["unit"],
                self._similar_history(entry["food"]), self._about(dt_util.now()),
                self._keys(),
            )
            ai_key = estimate["food_key"]
            entry.update(
                kcal=estimate["kcal"], water_ml=estimate["water_ml"],
                confidence=estimate["confidence"],
            )
            if food_changed:
                entry["recipe_id"] = None
            for key in macros.KEYS:
                entry.pop(key, None)  # estimated again for the new food
            if "color" not in fixes:
                entry["color"] = estimate["color"]
            ai_swap = estimate["lighter_swap"]
        else:
            if food_changed:
                entry["recipe_id"] = None
            if "amount" in fixes and not unit_changed and old_amount > 0:
                ratio = entry["amount"] / old_amount
                entry["kcal"] = round(entry["kcal"] * ratio)
                entry["water_ml"] = round(entry["water_ml"] * ratio)
                _scale_protein(entry, ratio)
        if food_changed and not custom:
            entry["food_key"] = foodkeys.resolve(ai_key, entry["food"], self.store.foods)
        if "kcal" in fixes:
            entry["kcal"] = int(fixes["kcal"])
        if "water_ml" in fixes:
            entry["water_ml"] = int(fixes["water_ml"])
        _check_water(entry["water_ml"])
        return ai_swap

    def _water_nudge(self, entry: dict[str, Any]) -> str | None:
        """A drink reminder for a food entry when no drink was logged lately."""
        if entry["water_ml"] > 0:
            return None
        stamp = _ts(entry)
        if dt_util.now() - stamp > timedelta(hours=NUDGE_MAX_AGE_HOURS):
            return None
        earlier = [
            _ts(e)
            for e in self.store.entries_between(day_bounds(day_of(stamp))[0], stamp)
            if e["water_ml"] > 0
        ]
        last = max(earlier, default=None)
        if last and stamp - last < timedelta(hours=WATER_NUDGE_HOURS):
            return None
        return feedback.nudge_text(dt_util.as_local(last).strftime("%H:%M") if last else None)

    async def _store_and_reply(self, entry: dict[str, Any], ai_swap: str = "") -> dict[str, Any]:
        nudge = self._water_nudge(entry)
        swap: dict[str, Any] | None = None
        if entry["color"] == "orange":
            swap = lighter_swap(self.store.entries, entry, dt_util.now()) or (
                {"text": ai_swap} if ai_swap else None
            )
        foodkeys.register(self.store.foods, entry["food_key"], entry["food"])
        await self.store.async_add_entry(entry)
        await self._recompute_meals({day_of(_ts(entry))})
        await self._update_rows([day_of(_ts(entry))])
        await self._changed()
        await self._estimate_macros_for_reply()
        self._schedule_macros()
        today = await self.async_status()
        drink = entry["water_ml"] > 0 and entry["kcal"] <= LOW_KCAL_DRINK
        idea = None if drink else await self._snack(today, compute=True)
        if idea:
            today["snack_idea"] = idea
        hint = self._entry_hint(entry, today)
        evening = dt_util.now().hour >= TOMORROW_FROM_HOUR
        last_takeout = self._last_takeout(entry)
        return {
            "entry": self._entry_view(entry),
            "today": today,
            "speech": feedback.log_speech(
                entry, today, swap, nudge, hint, evening, idea["speech"] if idea else "", last_takeout
            ),
            "nudge": nudge,
            "activity_hint": hint,
        }

    def _entry_hint(self, entry: dict[str, Any], status: dict[str, Any]) -> dict[str, Any] | None:
        """The day's hint for a fresh entry that is not a drink."""
        if entry["water_ml"] > 0 and entry["kcal"] <= LOW_KCAL_DRINK:
            return None
        if dt_util.now() - _ts(entry) > timedelta(hours=NUDGE_MAX_AGE_HOURS):
            return None
        hint: dict[str, Any] | None = status["activity_hint"]
        return hint

    def _media_id(self, value: str) -> str:
        """Media-source id for a media-source id or a path under a media directory."""
        if is_media_source_id(value):
            return value
        if posixpath.isabs(value):
            # Lexical only: normalise "..", no disk access in the event loop.
            path = PurePosixPath(posixpath.normpath(value))
            for name, root in self.hass.config.media_dirs.items():
                try:
                    relative = path.relative_to(root)
                except ValueError:
                    continue
                return generate_media_source_id("media_source", f"{name}/{relative.as_posix()}")
        raise ServiceValidationError(
            f"'{value}' is neither a media-source id nor a path under a media directory"
        )

    @staticmethod
    def _check_health_values(entry: dict[str, Any], changes: dict[str, Any]) -> None:
        """A locked entry keeps the values that went to Health; the rest may change."""
        changed = [
            word
            for word, differs in (
                ("kilocalories", "kcal" in changes and changes["kcal"] != entry["kcal"]),
                ("water", "water_ml" in changes and changes["water_ml"] != entry["water_ml"]),
                ("amount", "amount" in changes and changes["amount"] != entry["amount"]),
                ("time", "ts" in changes and _ts(changes) != _ts(entry)),
            )
            if differs
        ]
        if changed:
            raise ServiceValidationError(
                f"That entry is already in Apple Health, so I can't change its {' and '.join(changed)}. "
                "Log a correction instead."
            )

    async def async_update_entry(self, entry_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        """Change fields of an entry and return today's status."""
        changes = dict(changes)
        if "when" in changes:
            changes["ts"] = dt_util.as_local(changes.pop("when")).isoformat()
        if "amount" in changes:
            changes["amount"] = float(changes["amount"])
        if "water_ml" in changes:
            changes["water_ml"] = int(changes["water_ml"])
            _check_water(changes["water_ml"])
        if "recipe_id" in changes:  # as given, no lookup; empty clears
            changes["recipe_id"] = changes["recipe_id"].strip() or None
        old = self.store.get_entry(entry_id)
        if "vessel" in changes:
            changes["vessel_id"] = self._known_vessel(changes.pop("vessel"))["id"]
        if old is not None and "water_ml" not in changes and old["water_ml"] > 0 and (
            "amount" in changes or "vessel_id" in changes
        ):
            # A drink in a container of known size keeps its water in step with the amount.
            known = self._known_for(changes.get("vessel_id", old.get("vessel_id")))
            ml = boxes.container_ml(known, changes.get("unit", old["unit"]), changes.get("amount", old["amount"]))
            if ml:
                _check_water(ml)
                changes["water_ml"] = ml
        if old is not None and is_locked(old):
            self._check_health_values(old, changes)
        if old is not None and {"food", "kcal", "amount", "unit"} & changes.keys():
            for key in macros.KEYS:
                old.pop(key, None)  # stale now, estimated again
        days = [day_of(_ts(old))] if old else []
        if "food" in changes and "food_key" not in changes:
            changes["food_key"] = foodkeys.resolve(None, changes["food"], self.store.foods)
        if await self.store.async_update_entry(entry_id, changes) is None:
            raise ServiceValidationError(f"No entry with id {entry_id}")
        updated = self.store.get_entry(entry_id) or old
        assert updated is not None
        foodkeys.register(self.store.foods, updated["food_key"], updated["food"])
        days.append(day_of(_ts(updated)))
        await self._recompute_meals(set(days))
        await self._update_rows(days)
        await self._changed()
        self._schedule_macros()
        return await self.async_status()

    async def async_health_pending(self, limit: int) -> dict[str, Any]:
        """Unsynced Health values of the last 30 tracker days, oldest first."""
        start = day_bounds(day_of(dt_util.now()) - timedelta(days=HEALTH_WINDOW_DAYS - 1))[0]
        rows: list[tuple[datetime, dict[str, Any]]] = []
        empty = []
        ready = dt_util.now() - timedelta(minutes=HEALTH_GRACE_MINUTES)
        for entry in self.store.entries:
            if entry["health_synced"] or _ts(entry) < start or _ts(entry) > ready:
                continue
            items = entry_items(entry)
            if not items:
                empty.append(entry["id"])
            done = set(entry.get("health_marked", []))
            rows += [(_ts(entry), item) for item in items if item["id"] not in done]
        if empty:
            await self.store.async_sync_empty_entries(empty)
        rows += [
            (_ts(w), weight_item(w)) for w in self.store.weights if not w["health_synced"] and _ts(w) >= start
        ]
        rows.sort(key=lambda row: row[0])
        return {"items": [item for _, item in rows[:limit]]}

    async def async_health_mark_synced(self, ids: list[str]) -> dict[str, Any]:
        """Mark Health items as written; unknown ids are ignored."""
        return {"marked": await self.store.async_mark_health(ids)}

    async def async_log_weight(self, kg: float, when: datetime | None, source: str) -> dict[str, Any]:
        """Store a weight for the Health outbox; the trend still comes from the Health sensor."""
        now = dt_util.now()
        weight = {
            "id": str(uuid.uuid4()),
            "ts": dt_util.as_local(when or now).isoformat(),
            "kg": round(kg, 1),
            "source": source,
            "health_synced": False,
        }
        await self.store.async_add_weight(weight)
        speech = f"Logged {weight['kg']:.1f} kilograms."
        today = day_of(now)
        trend = trend_weights(await self._readings(now), today).get(today)
        if trend is not None:
            speech += f" Your trend weight is {trend:.1f} kilograms."
        return {"weight": weight, "speech": speech}

    async def async_photo_text(self, media_id: str, topic: str, note: str | None) -> dict[str, Any]:
        """Text read from a photo for a topic; nothing is stored."""
        return {"topic": topic, **await self._ai.async_photo_text(media_id, topic, note)}

    async def async_delete_entry(self, entry_id: str) -> dict[str, Any]:
        """Delete an entry and return today's status."""
        old = self.store.get_entry(entry_id)
        if old is not None and is_locked(old):
            raise ServiceValidationError("That entry is already in Apple Health, so I can't delete it.")
        if not await self.store.async_delete_entry(entry_id):
            raise ServiceValidationError(f"No entry with id {entry_id}")
        await self._recompute_meals({day_of(_ts(old))} if old else set())
        await self._update_rows([day_of(_ts(old))] if old else [])
        await self._changed()
        return await self.async_status()

    def list_entries(self, start: date | None, end: date | None) -> dict[str, Any]:
        """Entries and per-day totals of the tracking days start..end (inclusive), default today."""
        first = start or day_of(dt_util.now())
        last = end or first
        entries = self.store.entries_between(day_bounds(first)[0], day_bounds(last)[1])
        days = {
            (first + timedelta(days=n)).isoformat(): {
                "logged": self.store.is_logged(first + timedelta(days=n)),
                "kcal": 0,
                "water_ml": 0,
                "fast": self._is_fast(first + timedelta(days=n)),
                "sick": self.store.is_sick(first + timedelta(days=n)),
            }
            for n in range((last - first).days + 1)
        }
        for entry in entries:
            day = days[day_of(_ts(entry)).isoformat()]
            day["kcal"] += entry["kcal"]
            day["water_ml"] += entry["water_ml"]
        return {"entries": [self._entry_view(e) for e in entries], "days": days}

    async def async_set_day_sick(self, day: date | None, sick: bool) -> dict[str, Any]:
        """Mark a tracker day (default today) as a sick day or not."""
        day = day or day_of(dt_util.now())
        await self.store.async_set_day_sick(day, sick)
        await self._update_rows([day])
        await self._changed()
        return {"date": day.isoformat(), "sick": sick}

    async def async_set_day_logged(self, day: date | None, logged: bool) -> dict[str, Any]:
        """Mark a tracker day (default today) as fully logged or not."""
        day = day or day_of(dt_util.now())
        await self.store.async_set_day_logged(day, logged)
        await self._update_rows([day])
        await self._changed()
        return {"date": day.isoformat(), "logged": logged}

    # --- daily log ----------------------------------------------------

    def _day_state(self, day: date) -> dict[str, Any]:
        """Totals and flags of a day from the entries."""
        entries = self.store.entries_between(*day_bounds(day))
        return {
            **totals(entries),
            "logged": self.store.is_logged(day),
            "fast": self._is_fast(day),
            "sick": self.store.is_sick(day),
        }

    async def _update_rows(self, days: list[date]) -> None:
        """Apply corrections to the stored rows of past days; budget values stay."""
        changed = {}
        for day in set(days):
            row = self.store.days_log.get(day.isoformat())
            if row:
                state = self._day_state(day)
                changed[day] = {**row, **{k: v for k, v in state.items() if k != "fast"}}
        if changed:
            await self.store.async_set_day_rows(changed)

    def _past_row(
        self, day: date, weights: dict[date, float], trend: dict[date, float]
    ) -> dict[str, Any]:
        """A row from the entries alone: no budget values."""
        value = trend.get(day)
        return {
            "date": day.isoformat(),
            **{field: None for field in BUDGET_FIELDS},
            "trend_weight": round(value, 2) if value is not None else None,
            "weight": weights.get(day),
            **self._day_state(day),
        }

    async def _rows_without_snapshot(self, days: list[date], now: datetime) -> dict[date, dict[str, Any]]:
        readings = await self._readings(now)
        trend = trend_weights(readings, max(days)) if readings else {}
        weights = dict(readings)
        return {day: self._past_row(day, weights, trend) for day in days}

    async def async_close_day(self, now: datetime) -> None:
        """At the rollover: store the row of the day that just ended."""
        day = day_of(now) - timedelta(days=1)
        live = self._live.get(day)
        if live:
            await self.store.async_set_day_rows({day: {**live, **self._day_state(day)}})
        else:
            await self.store.async_set_day_rows(await self._rows_without_snapshot([day], now))

    async def async_backfill(self) -> None:
        """Add rows, without budget values, for past days that have none."""
        entries = self.store.entries
        if not entries:
            return
        await self._backfill_identity(entries)
        now = dt_util.now()
        first, last = day_of(_ts(entries[0])), day_of(now) - timedelta(days=1)
        missing = [
            first + timedelta(days=n)
            for n in range((last - first).days + 1)
            if (first + timedelta(days=n)).isoformat() not in self.store.days_log
        ]
        if missing:
            await self.store.async_set_day_rows(await self._rows_without_snapshot(missing, now))

    async def _backfill_identity(self, entries: list[dict[str, Any]]) -> None:
        """Keys (without the AI) and meals for entries from before they existed."""
        for entry in entries:
            if not entry.get("food_key"):
                entry["food_key"] = foodkeys.resolve(None, entry["food"], self.store.foods)
                foodkeys.register(self.store.foods, entry["food_key"], entry["food"])
        days = {day_of(_ts(e)) for e in entries if "meal_id" not in e}
        await self._recompute_meals(days)

    async def async_daily_summary(self, start: date | None, end: date | None) -> dict[str, Any]:
        """Stored rows and today's live row for a range (default the last 30 days)."""
        today = day_of(dt_util.now())
        end = end or today
        start = start or end - timedelta(days=29)
        if start > end:
            raise ServiceValidationError("start is after end")
        days = [
            {**row, "final": True}
            for iso, row in sorted(self.store.days_log.items())
            if start <= date.fromisoformat(iso) <= end
        ]
        if start <= today <= end:
            days.append({**row_from_status(await self.async_status()), "final": False})
        return {"days": days}

    def export_data(
        self, start: date | None, end: date | None
    ) -> tuple[date, date, list[dict[str, Any]], list[dict[str, Any]]]:
        """Effective range, finished-day rows and entries for an export."""
        log = {date.fromisoformat(iso): row for iso, row in self.store.days_log.items()}
        known = list(log) + [day_of(_ts(e)) for e in self.store.entries[:1]]
        start = start or (min(known) if known else day_of(dt_util.now()))
        end = end or (max(log) if log else start)
        if start > end:
            raise ServiceValidationError("start is after end")
        rows = [row for day, row in sorted(log.items()) if start <= day <= end]
        entries = self.store.entries_between(day_bounds(start)[0], day_bounds(end)[1])
        return start, end, rows, entries

    async def async_export_csv(self, start: date | None, end: date | None) -> dict[str, Any]:
        """Signed, 24 h download links for the CSV export view."""
        start, end, rows, entries = self.export_data(start, end)
        query = f"?start={start.isoformat()}&end={end.isoformat()}"

        def link(kind: str) -> str:
            return async_sign_path(
                self.hass, f"{EXPORT_URL}/{kind}.csv{query}", timedelta(hours=24)
            )

        return {
            "daily_url": link("daily"),
            "entries_url": link("entries"),
            "rows": len(rows),
            "entries": len(entries),
        }

    # --- budget and status --------------------------------------------

    def _daily_totals(self, today: date) -> dict[date, int]:
        start = day_bounds(today - timedelta(days=WINDOW_DAYS))[0]
        totals: dict[date, int] = defaultdict(int)
        for entry in self.store.entries_between(start, day_bounds(today)[0]):
            totals[day_of(_ts(entry))] += entry["kcal"]
        return totals

    async def _readings(self, now: datetime) -> list[tuple[date, float]]:
        raw = await async_weight_readings(self.hass, self._conf[CONF_WEIGHT_ENTITY], now)
        return daily_last(raw)

    async def _active(self, now: datetime) -> dict[date, float]:
        return await async_active_energy(
            self.hass, self._conf[CONF_ACTIVE_ENERGY_ENTITY], now
        )

    async def async_tdee(self) -> TdeeEstimate:
        """Energy use without activity, computed and blended once per tracking day."""
        now = dt_util.now()
        today = day_of(now)
        if self._tdee_cache and self._tdee_cache[0] == today:
            return self._tdee_cache[1]
        stored = self.store.tdee
        if stored and stored["date"] == today.isoformat():
            estimate = TdeeEstimate(stored["tdee"], stored["source"], stored["days_used"])
        else:
            estimate = compute_tdee(
                self._daily_totals(today),
                await self._readings(now),
                await self._active(now),
                today,
                self.store.excluded_days | self.store.sick_days,  # a sick day is not typical intake
                {
                    d
                    for n in range(1, WINDOW_DAYS + 1)
                    if self._is_fast(d := today - timedelta(days=n))
                },
            )
            estimate = blend_tdee(estimate, stored["tdee"] if stored else None)
            if estimate.tdee is not None:
                await self.store.async_set_tdee(
                    {
                        "tdee": estimate.tdee,
                        "date": today.isoformat(),
                        "source": estimate.source,
                        "days_used": estimate.days_used,
                    }
                )
        self._tdee_cache = (today, estimate)
        self.last_tdee = estimate
        return estimate

    def _usual_intake_after(self, now: datetime) -> int | None:
        """Median kcal eaten after this clock time on the last complete days; None with too few."""
        today = day_of(now)
        first = today - timedelta(days=PROJECTION_DAYS)
        by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
        for entry in self.store.entries_between(day_bounds(first)[0], day_bounds(today)[0]):
            by_day[day_of(_ts(entry))].append(entry)
        clock = now.timetz().replace(tzinfo=None)
        after: list[int] = []
        for n in range(1, PROJECTION_DAYS + 1):
            day = today - timedelta(days=n)
            entries = by_day.get(day, [])
            if (
                self._is_fast(day)
                or not self.store.is_logged(day)
                or sum(e["kcal"] for e in entries) < MIN_COMPLETE_DAY_KCAL
            ):
                continue
            cutoff = datetime.combine(day, clock, tzinfo=now.tzinfo)
            after.append(sum(e["kcal"] for e in entries if _ts(e) >= cutoff))
        return round(median(after)) if len(after) >= PROJECTION_MIN_DAYS else None

    def _activity_hint(
        self, now: datetime, eaten: int, high: int, weight_kg: float
    ) -> dict[str, Any] | None:
        if eaten > high:
            return activity_hint("overshoot", eaten - high, weight_kg)
        if time(PROJECTION_FROM_HOUR) <= now.timetz().replace(tzinfo=None) < time(PROJECTION_TO_HOUR):
            usual = self._usual_intake_after(now)
            if usual is not None and eaten + usual > high:
                return activity_hint("projection", eaten + usual - high, weight_kg)
        return None

    async def async_status(self, day: date | None = None, compute_snack: bool = False) -> dict[str, Any]:
        """Budget, intake and suggestions for a tracking day."""
        now = dt_util.now()
        today = day_of(now)
        day = day or today
        start, end = day_bounds(day)
        entries = self.store.entries_between(start, end)
        colors = {color: 0 for color in COLORS}
        for entry in entries:
            colors[entry["color"]] += entry["kcal"]
        eaten = sum(colors.values())
        water = sum(e["water_ml"] for e in entries)
        water_goal = self._conf.get(CONF_WATER_GOAL, DEFAULT_WATER_GOAL_ML)

        estimate = await self.async_tdee()
        readings = [r for r in await self._readings(now) if r[0] <= day]
        trend = trend_weights(readings, day).get(day)
        goal = self._conf[CONF_GOAL_KG_PER_WEEK]
        target = self._conf[CONF_TARGET_WEIGHT]
        effective = effective_goal(trend, target, goal)
        base_budget = compute_base_budget(
            estimate.tdee, effective, self._conf[CONF_START_BUDGET]
        )
        active = (await self._active(now)).get(day, 0)
        bonus = activity_bonus(active)
        budget = base_budget + bonus
        remaining = budget - eaten
        fast = self._is_fast(day)
        sick = self.store.is_sick(day)
        low, high = compute_range(
            base_budget,
            bonus,
            self._conf.get(CONF_RANGE_BELOW, DEFAULT_RANGE_BELOW),
            self._conf.get(CONF_RANGE_ABOVE, DEFAULT_RANGE_ABOVE),
        )
        reach = target_date(day, trend, target, effective)
        eating_out_used = self._eating_out_used(day)

        weight_kg = trend if trend is not None else (readings[-1][1] if readings else FALLBACK_WEIGHT_KG)
        hint = None if fast or sick or day != today else self._activity_hint(now, eaten, high, weight_kg)

        status: dict[str, Any] = {
            "date": day.isoformat(),
            "budget": budget,
            "base_budget": base_budget,
            "activity_bonus": bonus,
            "active_energy": round(active),
            "eaten": eaten,
            "water_ml": water,
            "water_goal_ml": water_goal,
            "water_left_ml": max(0, water_goal - water),
            "remaining": remaining,
            "range_low": low,
            "range_high": high,
            "range_position": "sick" if sick else "fasting" if fast else range_position(eaten, low, high),
            "range_deviation": 0 if fast or sick else min(eaten - low, 0) + max(eaten - high, 0),
            "fast_day": fast,
            "sick_day": sick,
            "to_range_low": max(0, low - eaten),
            "to_range_high": high - eaten,
            "colors": colors,
            "macros": macros.split(entries),
            "activity_hint": hint,
            "entries": [self._entry_view(e) for e in entries],
            "pending": [self._with_url(p) for p in self.store.pending()],
            "containers": self.containers(),
            "tdee": round(estimate.tdee) if estimate.tdee is not None else None,
            "tdee_source": estimate.source,
            "trend_weight": round(trend, 2) if trend is not None else None,
            "target_weight": target,
            "to_target": to_target(trend, target, goal),
            "target_date": reach.isoformat() if reach else None,
            "effective_goal": effective,
            "target_reached": target_reached(trend, target, goal),
            "day_logged": self.store.is_logged(day),
            "weight": next((kg for d, kg in readings if d == day), None),
            "eating_out_used": eating_out_used,
            "eating_out_left": self._eating_out_left(eating_out_used),
            "suggestions": (
                suggest(
                    self.store.entries,
                    high - eaten,
                    now,
                    exclude_orange=feedback.orange_heavy(colors, eaten),
                )
                if day == today and not fast and not sick
                else []
            ),
        }
        idea = await self._snack(status, compute_snack)
        if idea:
            status["snack_idea"] = idea
        appendix = idea["speech"] if idea else ""
        meal = mealideas.meal_at(now)
        if not idea and day == today and meal != "snack" and not mealideas.has_entry(entries, meal):
            if ideas := await self._meal_ideas(status, meal, compute_snack):
                status["meal_ideas"] = ideas
                appendix = mealideas.speech(meal, ideas, limit=1)
        status["speech"] = feedback.status_speech(status, now.hour >= TOMORROW_FROM_HOUR, appendix)
        if day == today:
            self._live[day] = row_from_status(status)
            for old in [d for d in self._live if d < today - timedelta(days=2)]:
                del self._live[old]
        return status

    def _snack_context(self, now: datetime) -> str:
        idea = self._cached_snack(day_of(now))
        return snack.context_text(idea) if idea else ""

    def _vessel_summary(self) -> str:
        return registry.summary(self.list_vessels()["vessels"])

    async def async_snapshot(self) -> dict[str, Any]:
        """Everything the sensors show."""
        now = dt_util.now()
        today = day_of(now)
        status = await self.async_status()
        recent = [
            kcal
            for day, kcal in self._daily_totals(today).items()
            if today - timedelta(days=AVG_DAYS) <= day < today and kcal >= MIN_COMPLETE_DAY_KCAL
        ]
        entries = self.store.entries
        foods = context.frequent_foods(entries, now)
        return {
            "context": context.agent_text(
                status, foods, now, self._vessel_summary(), self._snack_context(now),
                customfoods.about_text(self.store.foods), self._meal_context(now),
                standard_meals.about_text(self.store.standard_meals),
            ),
            "pending_count": len(status["pending"]),
            "todays_meal": self._todays_meal(),
            "status": status,
            "tdee_days_used": self.last_tdee.days_used if self.last_tdee else 0,
            "intake_7d_avg": round(sum(recent) / len(recent)) if recent else None,
            "last_entry": entries[-1] if entries else None,
            "day_start": day_bounds(today)[0],
        }

