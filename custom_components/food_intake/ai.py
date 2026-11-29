"""Prompts and parsing for the AI task."""

from __future__ import annotations

from collections.abc import Sequence
import json
import logging
import mimetypes
from time import monotonic
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .const import COLORS, CONFIDENCES
from .containers import CONTAINER_UNITS
from .vessels import DESCRIPTION_MAX, VESSEL_TYPES

COLOR_GUIDE = (
    "Noom colours by calorie density: green is below 1 kcal/g (vegetables, fruit, "
    "soups, most whole foods with lots of water), yellow is 1 to 2.4 kcal/g, "
    "orange is above 2.4 kcal/g (oils, nuts, cheese, sweets, fried food)."
)
_LOGGER = logging.getLogger(__name__)
SNACK_ITEMS = 4
_TASK_PREFIX = "Food Intake: "


def _number(description: str, *, maximum: float = 10000, step: float = 1) -> dict[str, Any]:
    return {
        "selector": {"number": {"min": 0, "max": maximum, "step": step, "mode": "box"}},
        "description": description,
        "required": True,
    }


def _select(description: str, options: Sequence[str], required: bool = True) -> dict[str, Any]:
    return {
        "selector": {"select": {"options": list(options)}},
        "description": description,
        "required": required,
    }


def _text(description: str, required: bool = True) -> dict[str, Any]:
    return {"selector": {"text": {}}, "description": description, "required": required}


WATER_FIELD = "Drinkable fluid in ml: plain water 250 per glass, coffee or tea its volume, soup its liquid, solid food 0"
WATER_GUIDE = (
    "Also give water_ml, the drinkable fluid of the entry: plain water is 250 ml per "
    "glass, coffee or tea about its volume, soup its liquid, solid food 0. Plain water "
    "has 0 kcal and is green."
)
UNIT_GUIDE = (
    f"Also give unit, what the amount is counted in, one of: {', '.join(CONTAINER_UNITS)}. "
    "Drinks never go on a plate."
)
VESSEL_GUIDE = (
    "If the photo shows a plate, glass, cup, mug, bottle or bowl, say which one it is: "
    "give its id in vessel_id when it is one of the known vessels; otherwise describe it "
    "in new_vessel_type and new_vessel_description (shape, colour, pattern, material, rim, "
    f"approximate diameter or height, under {DESCRIPTION_MAX} characters)."
)
SCENES = ("food", "empty_vessel_on_scale", "food_on_scale")
SCALE_GUIDE = (
    "Look for a kitchen scale (a flat platform with a digital display) in the photo. "
    "Set scene to empty_vessel_on_scale (an empty dish on the scale), food_on_scale (food, "
    "with or without a dish, on the scale) or food, and scene food only when no kitchen "
    "scale is visible. Give scale_reading_g, the number on the display in grams (convert "
    "kg, oz or lb to grams), with scale_confidence, even when you are unsure; leave it out "
    "only when the display is not visible. For food_on_scale also give kcal_per_100g of the "
    "food and empty_dish_g, the weight of the empty dish in grams (empty_dish_g 0 when the "
    "food sits directly on the scale). Leave a field out instead of writing null."
)
KEY_FIELD = "Canonical English singular lowercase base food, e.g. apple, water, latte"
KEY_GUIDE = (
    "Also give food_key: the canonical English singular lowercase base food, without "
    "preparation, container, quantity or brand words (diced apple is apple, glass of plain "
    "water is water, tagliatelle with meat tomato sauce is tagliatelle bolognese)."
)
SWAP_FIELD = "Only if the colour is orange: a similar but lighter alternative, or empty"
SWAP_GUIDE = (
    "If the colour is orange, give lighter_swap: a short, friendly suggestion of a "
    "similar but lighter alternative in the same dish style, without judging the "
    "food; otherwise leave it empty."
)


def _swap(data: dict[str, Any]) -> str:
    value = data.get("lighter_swap")
    return value.strip() if isinstance(value, str) else ""


def _fail(what: str) -> HomeAssistantError:
    return HomeAssistantError(f"The AI task answer has no usable {what}")


def _kcal(data: dict[str, Any], key: str = "kcal") -> int:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise _fail(key)
    return round(value)


def _water(data: dict[str, Any]) -> int:
    """Drinkable millilitres of an entry; 0 when the answer has none."""
    value = data.get("water_ml")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return 0
    return round(value)


def _unit(data: dict[str, Any]) -> str | None:
    """The unit the AI chose, or None when it is missing or not in the list."""
    value = data.get("unit")
    return value if value in CONTAINER_UNITS else None


def _food_key(data: dict[str, Any]) -> str | None:
    value = data.get("food_key")
    return " ".join(value.lower().split())[:60] or None if isinstance(value, str) else None


def _color(data: dict[str, Any]) -> str:
    if data.get("color") not in COLORS:
        raise _fail("color")
    return data["color"]


def _confidence(data: dict[str, Any]) -> str | None:
    return data.get("confidence") if data.get("confidence") in CONFIDENCES else None


def _history(lines: Sequence[str], intro: str) -> str:
    if not lines:
        return ""
    return f"\n{intro}\n" + "\n".join(lines)


class AIClient:
    """Asks the configured AI task entity for estimates."""

    def __init__(self, hass: HomeAssistant, entity_id: str) -> None:
        self._hass = hass
        self._entity_id = entity_id

    async def _generate(
        self,
        name: str,
        instructions: str,
        structure: dict[str, Any],
        attachments: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        data: dict[str, Any] = {
            "task_name": _TASK_PREFIX + name,
            "entity_id": self._entity_id,
            "instructions": instructions,
            "structure": structure,
        }
        if attachments:
            data["attachments"] = attachments
        started = monotonic()
        try:
            response = await self._hass.services.async_call(
                "ai_task", "generate_data", data, blocking=True, return_response=True
            )
        finally:
            _LOGGER.debug(
                "%s took %d ms, prompt %d characters, %d attachments, %d fields",
                data["task_name"], (monotonic() - started) * 1000, len(instructions),
                len(attachments or []), len(structure),
            )
        result = response.get("data") if response else None
        _LOGGER.debug("%s result: %s", data["task_name"], json.dumps(result, default=str)[:2000])
        if not isinstance(result, dict):
            raise HomeAssistantError("The AI task returned no structured data")
        return result

    async def async_color(self, food: str) -> str:
        """Colour of a food."""
        data = await self._generate(
            "classify food",
            f"Classify the food '{food}'. {COLOR_GUIDE}",
            {"color": _select("Noom colour of the food", COLORS)},
        )
        return _color(data)

    async def async_estimate(
        self,
        food: str,
        amount: float,
        unit: str,
        history_lines: Sequence[str],
        about: str = "",
        keys: str = "",
    ) -> dict[str, Any]:
        """kcal, colour and confidence for a free-text food."""
        data = await self._generate(
            "estimate food",
            f"Estimate the kcal of: {amount:g} {unit} {food}. {COLOR_GUIDE} {SWAP_GUIDE} {WATER_GUIDE} {UNIT_GUIDE} {KEY_GUIDE}"
            + _history(
                history_lines,
                "The user's own earlier entries with similar names, as calibration:",
            )
            + (f"\n{about}" if about else "")
            + (f"\n{keys}" if keys else ""),
            {
                "kcal": _number("Total kcal for the whole amount"),
                "food_key": _text(KEY_FIELD, False),
                "color": _select("Noom colour", COLORS),
                "confidence": _select("How sure the estimate is", CONFIDENCES),
                "lighter_swap": _text(SWAP_FIELD, False),
                "water_ml": {**_number(WATER_FIELD), "required": False},
                "unit": _select("Unit of the amount", CONTAINER_UNITS, False),
            },
        )
        return {
            "unit": _unit(data),
            "food_key": _food_key(data),
            "kcal": _kcal(data),
            "color": _color(data),
            "confidence": _confidence(data),
            "lighter_swap": _swap(data),
            "water_ml": _water(data),
        }

    async def async_suggest_snack(
        self,
        gap_low: int,
        gap_mid: int,
        today_lines: Sequence[str],
        stock: Sequence[str],
        about: str = "",
    ) -> dict[str, Any]:
        """One snack from the stock that brings him into the range."""
        instructions = (
            f"Mario is {gap_low} kcal to the bottom of the range and about {max(gap_mid, 0)} kcal "
            "to the middle of the range. Suggest one snack from the stock list. It must be quick (no cooking "
            "beyond heating), protein-forward, reach at least the bottom of the range and at most the "
            "middle, use only items from the list, and name amounts for each item, such as 250 g or "
            "2 slices. Give up to four items, with kcal and protein_g per item and the totals."
            "\nOpen stock items (name: quantity at home):\n" + "\n".join(f"- {line}" for line in stock)
        )
        if today_lines:
            instructions += "\nWhat he ate today:\n" + "\n".join(f"- {line}" for line in today_lines)
        if about:
            instructions += f"\n{about}"
        structure: dict[str, Any] = {}
        for n in range(1, SNACK_ITEMS + 1):
            structure[f"item{n}_name"] = _text(f"Item {n} of the snack", n == 1)
            structure[f"item{n}_amount"] = _text(f"Amount of item {n}, such as 250 g", n == 1)
            structure[f"item{n}_kcal"] = {**_number(f"kcal of item {n}"), "required": False}
            structure[f"item{n}_protein_g"] = {**_number(f"Protein of item {n} in g", maximum=500), "required": False}
        structure["total_kcal"] = _number("Total kcal of the snack")
        structure["total_protein_g"] = _number("Total protein of the snack in g", maximum=500)
        data = await self._generate("suggest snack", instructions, structure)
        items = []
        for n in range(1, SNACK_ITEMS + 1):
            name = data.get(f"item{n}_name")
            if not isinstance(name, str) or not name.strip():
                continue
            amount = data.get(f"item{n}_amount")
            kcal = _non_negative(data, f"item{n}_kcal")
            protein = _non_negative(data, f"item{n}_protein_g")
            items.append({
                "name": name.strip(),
                "amount": amount.strip() if isinstance(amount, str) else "",
                "kcal": round(kcal) if kcal is not None else None,
                "protein_g": round(protein) if protein is not None else None,
            })
        if not items:
            raise _fail("items")
        total = _non_negative(data, "total_kcal")
        if total is None:
            if any(i["kcal"] is None for i in items):
                raise _fail("total_kcal")
            total = sum(i["kcal"] for i in items)
        protein_total = _non_negative(data, "total_protein_g")
        return {
            "items": items,
            "total_kcal": round(total),
            "total_protein_g": round(protein_total) if protein_total is not None else 0,
        }

    async def async_estimate_recipe(self, recipe: dict[str, Any]) -> dict[str, Any]:
        """kcal per serving and colour of a recipe."""
        servings = recipe.get("servings")
        serving_text = (
            f"The recipe makes {servings:g} servings."
            if servings
            else "The number of servings is not given; assume a typical serving."
        )
        data = await self._generate(
            "estimate recipe",
            f"Estimate the kcal per serving of the recipe '{recipe['title']}'. "
            f"Ingredients: {', '.join(map(str, recipe.get('ingredients', [])))}. "
            f"{serving_text} {COLOR_GUIDE}",
            {
                "kcal_per_serving": _number("kcal in one serving", maximum=5000),
                "color": _select("Noom colour of the dish", COLORS),
            },
        )
        return {"kcal_per_serving": _kcal(data, "kcal_per_serving"), "color": _color(data)}

    async def async_portion_grams(self, product: str) -> int:
        """Grams of one portion of a packaged product."""
        data = await self._generate(
            "portion size",
            f"How many grams is one typical portion of: {product}?",
            {"grams": _number("Grams in one portion", maximum=5000)},
        )
        grams = _kcal(data, "grams")
        if grams == 0:
            raise _fail("grams")
        return grams

    async def async_estimate_portion(
        self,
        food: str,
        amount: float,
        unit: str,
        kcal_per_serving: int,
        history_lines: Sequence[str],
    ) -> dict[str, Any]:
        """kcal of an amount of a known recipe."""
        data = await self._generate(
            "estimate portion",
            f"The user ate {amount:g} {unit} of '{food}'. The recipe has "
            f"{kcal_per_serving} kcal per serving. Estimate the kcal of what was eaten; "
            "a plate is usually about one serving, but use your judgement."
            + _history(
                history_lines,
                "The user's earlier entries of this recipe, as calibration:",
            ),
            {
                "kcal": _number("kcal of the eaten amount"),
                "confidence": _select("How sure the estimate is", CONFIDENCES),
            },
        )
        return {"kcal": _kcal(data), "confidence": _confidence(data)}

    async def async_analyse_photo(
        self,
        before: str,
        after: str | None,
        titles: Sequence[str],
        note: str | None,
        about: str = "",
        vessels: str = "",
        keys: str = "",
    ) -> dict[str, Any]:
        """Identify the food on a photo and how much of it was eaten."""
        attachments = [_attachment(before)] + ([_attachment(after)] if after else [])
        if after:
            photos = (
                "Two photos are attached: the before photo shows the full plate, "
                "the after photo shows what is left."
            )
            eaten = "Estimate the fraction eaten from the after photo."
        else:
            photos = "One photo is attached of what the user is eating or ate."
            eaten = (
                "If the photo clearly shows leftovers or an emptied plate, estimate "
                "the eaten part as fraction_eaten and kcal_total_plate as the full "
                "portion; otherwise fraction_eaten = 1."
            )
        instructions = (
            f"{photos} Identify the food and estimate the kcal of what is on the plate "
            f"(the full portion). {eaten} kcal_eaten is kcal_total_plate times "
            f"fraction_eaten. {COLOR_GUIDE} {SWAP_GUIDE} {WATER_GUIDE} {UNIT_GUIDE} {VESSEL_GUIDE} {SCALE_GUIDE} {KEY_GUIDE}"
        )
        if vessels:
            instructions += f"\n{vessels}"
        if keys:
            instructions += f"\n{keys}"
        if titles:
            instructions += (
                "\nIf it looks like one of the user's recipes, put its exact title in "
                "recipe_match_hint. Recipes: " + "; ".join(titles)
            )
        if note:
            instructions += f"\nNote from the user: {note}"
        if about:
            instructions += f"\n{about}"
        data = await self._generate(
            "analyse meal photo",
            instructions,
            {
                "food": _text("Short name of the dish"),
                "kcal_total_plate": _number("kcal of the full portion on the plate"),
                "fraction_eaten": _number("Fraction eaten, 0 to 1", maximum=1, step=0.01),
                "kcal_eaten": _number("kcal of what was eaten"),
                "color": _select("Noom colour", COLORS),
                "confidence": _select("How sure the estimate is", CONFIDENCES),
                "recipe_match_hint": _text("Title of the matching recipe, or empty", False),
                "lighter_swap": _text(SWAP_FIELD, False),
                "water_ml": {**_number(WATER_FIELD), "required": False},
                "unit": _select("Unit of the portion", CONTAINER_UNITS, False),
                "food_key": _text(KEY_FIELD, False),
                "scene": _select("What the photo shows", SCENES, False),
                "scale_reading_g": {**_number("Kitchen scale reading in grams", maximum=20000, step=0.1), "required": False},
                "scale_confidence": _select("How sure the reading is", CONFIDENCES, False),
                "kcal_per_100g": {**_number("kcal per 100 g of the food on the scale", maximum=950, step=0.1), "required": False},
                "empty_dish_g": {**_number("Estimated weight of the empty dish in grams", maximum=5000, step=0.1), "required": False},
                "vessel_id": _text("Id of the known vessel on the photo, or empty", False),
                "new_vessel_type": _select("Type of a vessel not in the list", VESSEL_TYPES, False),
                "new_vessel_description": _text("Short visual description of that vessel", False),
            },
            attachments,
        )
        food = data.get("food")
        if not isinstance(food, str) or not food.strip():
            raise _fail("food")
        fraction = data.get("fraction_eaten")
        if not isinstance(fraction, (int, float)) or isinstance(fraction, bool):
            fraction = 1.0
        return {
            "food": food.strip(),
            "kcal": _kcal(data, "kcal_eaten"),
            "fraction": min(max(float(fraction), 0.0), 1.0),
            "color": _color(data),
            "confidence": _confidence(data),
            "recipe_hint": (data.get("recipe_match_hint") or "").strip(),
            "lighter_swap": _swap(data),
            "water_ml": _water(data),
            "unit": _unit(data),
            "vessel_id": (data.get("vessel_id") or "").strip() or None,
            "new_vessel": _new_vessel(data),
            "food_key": _food_key(data),
            "scene": data.get("scene") if data.get("scene") in SCENES else "food",
            "scale_g": _positive(data, "scale_reading_g"),
            "scale_uncertain": _confidence_of(data, "scale_confidence") == "low",
            "kcal_per_100g": _positive(data, "kcal_per_100g"),
            "empty_dish_g": _non_negative(data, "empty_dish_g"),
        }


def _positive(data: dict[str, Any], key: str) -> float | None:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return float(value)


def _non_negative(data: dict[str, Any], key: str) -> float | None:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    return float(value)


def _confidence_of(data: dict[str, Any], key: str) -> str | None:
    return data.get(key) if data.get(key) in CONFIDENCES else None


def _new_vessel(data: dict[str, Any]) -> dict[str, str] | None:
    kind, text = data.get("new_vessel_type"), data.get("new_vessel_description")
    if kind in VESSEL_TYPES and isinstance(text, str) and text.strip():
        return {"type": kind, "description": text.strip()[:DESCRIPTION_MAX]}
    return None


def _attachment(media_id: str) -> dict[str, str]:
    return {
        "media_content_id": media_id,
        "media_content_type": mimetypes.guess_type(media_id)[0] or "image/jpeg",
    }
