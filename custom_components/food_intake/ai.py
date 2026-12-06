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
from . import customfoods, mealideas
from .containers import CONTAINER_UNITS
from .vessels import DESCRIPTION_MAX, VESSEL_TYPES

COLOR_GUIDE = (
    "Noom colours by calorie density: green is below 1 kcal/g (vegetables, fruit, "
    "soups, most whole foods with lots of water), yellow is 1 to 2.4 kcal/g, "
    "orange is above 2.4 kcal/g (oils, nuts, cheese, sweets, fried food). "
    "Drinks do not fill up, so per ml: green below 0.4 kcal, yellow 0.4 to 0.5, orange above "
    "0.5 (latte with milk is orange). Soda and alcohol go one colour up."
)
_LOGGER = logging.getLogger(__name__)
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
    "Also give `water_ml`, the drinkable fluid of the entry: plain water is 250 ml per "
    "glass, coffee or tea about its volume, soup its liquid, solid food 0. Plain water "
    "has 0 kcal and is green."
)
UNIT_GUIDE = (
    f"Also give `unit`, what the amount is counted in, one of: {', '.join(CONTAINER_UNITS)}. "
    "Drinks never go on a plate."
)
VESSEL_GUIDE = (
    "`vessel` names the plate, glass, cup, mug, bottle or bowl on the photo: its id when it "
    "is one of the known vessels, new|<type>|<description> otherwise (type one of "
    f"{', '.join(VESSEL_TYPES)}; description of shape, colour, pattern, material, rim, "
    f"approximate diameter or height, under {DESCRIPTION_MAX} characters), or an empty "
    "string when no vessel is visible."
)
SCALE_GUIDE = (
    "Look for a kitchen scale (a flat platform with a digital display) in the photo. "
    "`scale` is an empty string when no kitchen scale is visible. With an empty dish on "
    "the scale write empty|<reading in grams>. With food, with or without a dish, on the "
    "scale write food|<reading in grams>|<kcal per 100 g of the food>|<dish weight in "
    "grams>, with the dish weight 0 when the food sits directly on the scale and use ? "
    "when you cannot tell. Convert kg, oz or lb to grams, and give the reading even when "
    "you are unsure; then add |unsure at the end."
)
SCALE_FIELD = "Kitchen scale: empty when none, empty|grams, or food|grams|kcal per 100 g|dish grams"
VESSEL_FIELD = "Vessel: empty when none, a known id, or new|type|description"
KEY_FIELD = "Canonical English singular lowercase base food, e.g. apple, water, latte"
OUT_GUIDE = (
    "Also say whether it is restaurant, delivery or takeout food; food made at home, "
    "a packaged product or a snack from the stock is not."
)
KEY_GUIDE = (
    "Also give `food_key`: the canonical English singular lowercase base food, without "
    "preparation, container, quantity or brand words (diced apple is apple, glass of plain "
    "water is water, tagliatelle with meat tomato sauce is tagliatelle bolognese)."
)
PHOTO_OUT_GUIDE = (
    "If the food is from a restaurant, delivery or takeout, end the food_key text with |out "
    "(for example pizza|out)."
)
SWAP_FIELD = "Only if the colour is orange: a similar but lighter alternative, or empty"
SWAP_GUIDE = (
    "If the colour is orange, give `lighter_swap`: a short, friendly suggestion of a "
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


PRIORITY_LABEL = "planned this week or cooked recently: more likely"


def _at_home(stock: Sequence[str]) -> str:
    """The stock as a prior for recognising food; empty without stock."""
    if not stock:
        return ""
    return "\nItems at home (more likely; use the product name when it fits):\n" + "\n".join(f"- {line}" for line in stock)


def _history(lines: Sequence[str], intro: str) -> str:
    if not lines:
        return ""
    return f"\n{intro}\n" + "\n".join(lines)


def _audience(meal: str) -> str:
    if meal == "dinner":
        return "his dinner plate."
    return "his own portion only: the family eats the normal recipe."


def _modifications(meal: str) -> str:
    if meal == "dinner":
        return "Add more protein from the stock list when possible (for example 2 eggs or 200 g skyr)."
    return (
        "For each idea name concrete modifications for his portion with amounts: fewer carbs for him (for "
        "example half the pasta or rice) and more protein (for example 150 g chicken breast or 2 "
        "eggs or 200 g skyr), with protein sources from the stock list when possible."
    )


def _preference(meal: str) -> str:
    if meal == "dinner":
        return (
            "Dinner is a quick meal with no cooking: cold, or ready in 10 minutes with at most warming "
            "something up or cooking eggs. No pasta, rice, potatoes or other grains to boil, no oven. "
            "Each idea is a complete plate made from the stock list (for example wholegrain bread with "
            "quark and vegetables, skyr with fruit, scrambled eggs with salad, edamame). Modifications "
            "are the components with amounts."
        )
    return "Prefer the planned meal of today, then the other meals of this week's plan, then dishes made from the stock list."


def _sizing(target: tuple[int, int, int] | None) -> str:
    """One meal's size when known, else aim at the middle of the range."""
    if target is None:
        return "Aim at the middle of the range for the whole idea."
    return (
        f"Size his portion for this one meal: about {target[0]} kcal, between {target[1]} and {target[2]} kcal. "
        "Never double the recipe servings to reach it; add protein instead."
    )


LEAN_RULE = (
    "When an idea adds protein, prefer lean sources with a high protein per kcal: skyr, quark, "
    "egg whites or eggs, edamame, chickpeas or lentils, lean chicken or fish, cottage cheese, tofu. "
    "Use nuts, seeds and full-fat cheese only as a small garnish of at most 15 g, or when no lean "
    "source is in stock or planned."
)
TAKEOUT_RULES = {
    "none": "Never suggest takeout.",
    "include": (
        "Include one takeout or restaurant idea with source takeout: the title is what to order and "
        "the modifications are lighter ways to order it, for example a Margherita and share the "
        "starter. The other ideas come from the plan and the stock."
    ),
    "fallback": (
        "Suggest takeout (source takeout, with a lighter way to order it in the modifications) "
        "only if neither the plan nor the stock gives a fitting idea."
    ),
}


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
        stock: Sequence[str] = (),
    ) -> dict[str, Any]:
        """kcal, colour and confidence for a free-text food."""
        data = await self._generate(
            "estimate food",
            f"Estimate the kcal of: {amount:g} {unit} {food}. {COLOR_GUIDE} {SWAP_GUIDE} {WATER_GUIDE} {UNIT_GUIDE} {KEY_GUIDE} {OUT_GUIDE}"
            + _history(
                history_lines,
                "The user's own earlier entries with similar names, as calibration:",
            )
            + (f"\n{about}" if about else "")
            + (f"\n{keys}" if keys else "")
            + _at_home(stock),
            {
                "kcal": _number("Total kcal for the whole amount"),
                "food_key": _text(KEY_FIELD, False),
                "color": _select("Noom colour", COLORS),
                "confidence": _select("How sure the estimate is", CONFIDENCES),
                "lighter_swap": _text(SWAP_FIELD, False),
                "water_ml": {**_number(WATER_FIELD), "required": False},
                "unit": _select("Unit of the amount", CONTAINER_UNITS, False),
                "eating_out": _select("yes for restaurant, delivery or takeout food, else no", ("yes", "no"), False),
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
            "eating_out": data.get("eating_out") == "yes",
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
            "to the middle of the range. Suggest one snack from the stock list. It must be quick (no "
            "cooking beyond heating), protein-forward, reach at least the bottom of the range and at "
            "most the middle, use only items from the list, and name amounts. "
            f"{LEAN_RULE} Give items as one text "
            "separated by semicolons, each with its amount, then the totals."
            "\nOpen stock items (name: quantity at home):\n" + "\n".join(f"- {line}" for line in stock)
        )
        if today_lines:
            instructions += "\nWhat he ate today:\n" + "\n".join(f"- {line}" for line in today_lines)
        if about:
            instructions += f"\n{about}"
        data = await self._generate(
            "suggest snack",
            instructions,
            {
                "items": _text("The snack's items separated by semicolons, each with its amount, e.g. 250 g edamame; 2 slices of bread; 50 g feta"),
                "total_kcal": _number("Total kcal of the snack"),
                "total_protein_g": _number("Total protein of the snack in g", maximum=500),
            },
        )
        text = data.get("items")
        items = [{"name": part.strip()} for part in text.split(";") if part.strip()] if isinstance(text, str) else []
        if not items:
            raise _fail("items")
        protein = _non_negative(data, "total_protein_g")
        return {
            "items": items,
            "total_kcal": _kcal(data, "total_kcal"),
            "total_protein_g": round(protein) if protein is not None else 0,
        }

    async def async_suggest_meal(
        self,
        meal: str,
        count: int,
        left: tuple[int, int, int],
        today_lines: Sequence[str],
        planned: Sequence[str],
        stock: Sequence[str],
        about: str = "",
        takeout: str = "none",
        target: tuple[int, int, int] | None = None,
    ) -> list[dict[str, Any]]:
        """Up to `count` ideas for Mario's own portion; each is one packed text."""
        low, mid, high = (max(n, 0) for n in left)
        instructions = (
            f"The meal is {meal}. Mario has {low} kcal to the bottom of the range, about {mid} kcal "
            f"to the middle of the range and {high} kcal to the top of the range. Suggest ideas for "
            f"{_audience(meal)} Give up to "
            f"{count} {'idea' if count == 1 else 'ideas'}, best first. "
            f"{_preference(meal)} {_modifications(meal)} "
            f"{LEAN_RULE} {_sizing(target)} "
            "Give each idea its Noom colour (green, yellow or orange). "
            "Never suggest anything that needs shopping unless the last part says needs: X. "
            f"{TAKEOUT_RULES[takeout]} Give every idea as one text: title|source|modifications|kcal|protein_g|"
            "color|needs. The source is planned, week or stock; modifications are separated by "
            "semicolons, ordered by importance: when an idea adds protein, that add-on must be one of the "
            "first two. For planned and week ideas the title is exactly the recipe title given below, "
            "with no modifications in the title; modifications only go in the modifications. "
            "kcal and protein_g are for his portion; needs is empty unless something must be bought."
        )
        if planned:
            instructions += "\nPlanned meals (per serving of the family recipe):\n" + "\n".join(f"- {l}" for l in planned)
        if stock:
            instructions += "\nOpen stock items (name: quantity at home):\n" + "\n".join(f"- {l}" for l in stock)
        if today_lines:
            instructions += "\nWhat he ate today:\n" + "\n".join(f"- {l}" for l in today_lines)
        if about:
            instructions += f"\n{about}"
        field = "Idea as title|source|modifications|kcal|protein_g|color|needs, e.g. Lentil curry|planned|half the rice; 2 eggs on top|650|38|green|"
        data = await self._generate(
            "suggest meal",
            instructions,
            {"idea1": _text(field), "idea2": _text(field, False), "idea3": _text(field, False)},
        )
        ideas = mealideas.parse(
            [data.get(f"idea{n}") for n in range(1, count + 1)], takeout != "none",
            target[2] if target and target[2] else None, meal == "dinner",
        )
        if not ideas:
            raise _fail("idea1")
        return ideas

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
            f"Estimate the kcal, protein, carbs and fat per serving of the recipe '{recipe['title']}'. "
            f"Ingredients: {', '.join(map(str, recipe.get('ingredients', [])))}. "
            "The ingredient names are mostly German; units are g, ml, l, TL (teaspoon) and "
            f"EL (tablespoon). {serving_text} {COLOR_GUIDE}",
            {
                "kcal_per_serving": _number("kcal in one serving", maximum=5000),
                "protein_g": _number("Protein in g in one serving", maximum=500),
                "carbs_g": _number("Carbs in g in one serving", maximum=1000),
                "fat_g": _number("Fat in g in one serving", maximum=500),
                "color": _select("Noom colour of the dish", COLORS),
            },
        )
        return {
            "kcal_per_serving": _kcal(data, "kcal_per_serving"),
            "protein_g": _grams(data, "protein_g"),
            "carbs_g": _grams(data, "carbs_g"),
            "fat_g": _grams(data, "fat_g"),
            "color": _color(data),
        }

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

    async def async_estimate_amount(
        self, food: str, amount: float, unit: str, basis: str, media_ids: Sequence[str] = ()
    ) -> float:
        """Grams or millilitres of an amount of a custom food, only the number."""
        measure = "millilitres" if basis == "ml" else "grams"
        data = await self._generate(
            "estimate amount",
            f"How many {measure} is {amount:g} {unit} of '{food}'? Give the number only.",
            {"grams": _number(f"Amount in {measure}", maximum=20000)},
            [_attachment(m) for m in media_ids],
        )
        value = data.get("grams")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            raise _fail("grams")
        return float(value)

    async def async_estimate_servings(
        self, food: str, amount: float, unit: str, media_ids: Sequence[str] = ()
    ) -> float:
        """How many servings of a composite food an amount is, only the number."""
        data = await self._generate(
            "estimate servings",
            f"One serving of '{food}' is the whole recipe. How many servings is {amount:g} {unit}? "
            "Give the number only.",
            {"servings": _number("Number of servings", maximum=50, step=0.1)},
            [_attachment(m) for m in media_ids],
        )
        value = data.get("servings")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            raise _fail("servings")
        return float(value)

    async def async_read_label(self, label_id: str, prepared_id: str | None) -> dict[str, Any]:
        """The values of a nutrition table, and what the prepared food looks like."""
        second = (
            "The second photo shows the food prepared; describe how it looks in `visual`, "
            "under 120 characters."
            if prepared_id
            else "There is no second photo: `visual` is an empty string."
        )
        data = await self._generate(
            "read nutrition label",
            "The first photo shows a nutrition table. `kcal` is the energy per 100 g or 100 ml; "
            "use kcal rather than kJ when both are printed. `nutrients` lists the other values "
            "per 100 g or 100 ml in grams as 'protein 12; carbs 60; sugar 5; fat 7; sat_fat 1.2; "
            "fiber 8; salt 0.01', leaving out any value you cannot read. `basis` is g for per "
            "100 g and ml for per 100 ml. `serving` is the serving size printed on the pack, such "
            "as '40 g' or '250 ml', or empty. `name` is the product name or brand when visible, "
            f"else empty. {second}",
            {
                "name": _text("Product name or brand, or empty"),
                "kcal": _number("kcal per 100 g or 100 ml"),
                "nutrients": _text("Other values per 100 g or 100 ml, e.g. protein 12; carbs 60"),
                "basis": _select("Per 100 g or per 100 ml", ("g", "ml")),
                "serving": _text("Printed serving size such as 40 g, or empty"),
                "visual": _text("Short look of the prepared food, or empty"),
            },
            [_attachment(label_id)] + ([_attachment(prepared_id)] if prepared_id else []),
        )
        name, visual = data.get("name"), data.get("visual")
        return {
            "name": name.strip() if isinstance(name, str) else "",
            "per_100": customfoods.full_per_100(
                {**customfoods.parse_nutrients(data.get("nutrients")), "kcal": _kcal(data)}
            ),
            "basis": "ml" if data.get("basis") == "ml" else "g",
            "serving": customfoods.parse_serving(data.get("serving")),
            "visual_description": visual.strip()[:120] or None if isinstance(visual, str) else None,
        }

    async def async_estimate_macros(self, lines: Sequence[str]) -> dict[int, tuple[float, float, float]]:
        """Protein, carbs and fat in g of logged entries, by line number; unreadable lines are left out."""
        data = await self._generate(
            "estimate macros",
            "Estimate protein, carbs and fat in grams for each logged entry below. The values are for "
            "the whole amount, and protein*4 + carbs*4 + fat*9 must be close to the given kcal. "
            "Answer in `lines`, one line per entry as number|protein|carbs|fat, separated by semicolons.\n"
            + "\n".join(lines),
            {"lines": _text("number|protein_g|carbs_g|fat_g per entry, separated by semicolons")},
        )
        result: dict[int, tuple[float, float, float]] = {}
        for part in str(data.get("lines", "")).split(";"):
            fields = [f.strip() for f in part.strip().split("|")]
            try:
                number, *grams = int(fields[0]), *(float(f) for f in fields[1:4])
            except (ValueError, IndexError):
                continue
            if len(grams) == 3 and all(0 <= g <= 2000 for g in grams):
                result[number] = (round(grams[0], 1), round(grams[1], 1), round(grams[2], 1))
        return result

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

    async def async_photo_text(self, media_id: str, topic: str, note: str | None) -> dict[str, str]:
        """Plain text read from a photo for one topic: shopping, inventory or weight."""
        instructions = f"One photo is attached. {PHOTO_TEXT_PROMPTS[topic]} Give how sure you are as `confidence`."
        if note:
            instructions += f"\nNote from the user: {note}"
        data = await self._generate(
            "read photo text",
            instructions,
            {
                "text": _text("The text for the topic"),
                "confidence": _select("How sure the reading is", CONFIDENCES),
            },
            [_attachment(media_id)],
        )
        text = data.get("text")
        if not isinstance(text, str) or not text.strip():
            raise _fail("text")
        return {"text": text.strip(), "confidence": _confidence(data) or "low"}

    async def async_analyse_photo(
        self,
        before: str,
        after: str | None,
        titles: Sequence[str],
        note: str | None,
        about: str = "",
        vessels: str = "",
        keys: str = "",
        customs: str = "",
        priority: Sequence[str] = (),
        stock: Sequence[str] = (),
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
                "the eaten part; otherwise the fraction eaten is 1."
            )
        instructions = (
            f"{photos} `food` is a short name of the dish. `fraction_eaten` is the part of "
            f"the full portion that was eaten. {eaten} `kcal_eaten` is the kcal of what was "
            f"eaten (the full portion times that fraction). {COLOR_GUIDE} Give it as `color`, "
            f"and give `confidence`, how sure the estimate is. {SWAP_GUIDE} {WATER_GUIDE} {UNIT_GUIDE} {VESSEL_GUIDE} {SCALE_GUIDE} {KEY_GUIDE} {PHOTO_OUT_GUIDE}"
        )
        if vessels:
            instructions += f"\n{vessels}"
        if keys:
            instructions += f"\n{keys}"
        if customs:
            instructions += f"\n{customs}"
        hint = "\nIf it looks like one of the user's recipes, put its exact title in recipe_match_hint."
        if priority:
            instructions += f"{hint} Recipes ({PRIORITY_LABEL}): " + "; ".join(priority) + "."
            if titles:
                instructions += " Other recipes he ate: " + "; ".join(titles) + "."
        elif titles:
            instructions += hint + " Recipes: " + "; ".join(titles)
        instructions += _at_home(stock)
        if note:
            instructions += f"\nNote from the user: {note}"
        if about:
            instructions += f"\n{about}"
        data = await self._generate(
            "analyse meal photo",
            instructions,
            {
                "food": _text("Short name of the dish"),
                "kcal_eaten": _number("kcal of what was eaten"),
                "fraction_eaten": _number("Fraction eaten, 0 to 1", maximum=1, step=0.01),
                "color": _select("Noom colour", COLORS),
                "confidence": _select("How sure the estimate is", CONFIDENCES),
                "water_ml": _number(WATER_FIELD),
                "unit": _select("Unit of the portion", CONTAINER_UNITS),
                "food_key": _text(KEY_FIELD),
                "scale": _text(SCALE_FIELD),
                "vessel": _text(VESSEL_FIELD),
                "recipe_match_hint": _text("Title of the matching recipe, or empty", False),
                "lighter_swap": _text(SWAP_FIELD, False),
            },
            attachments,
        )
        food = data.get("food")
        if not isinstance(food, str) or not food.strip():
            raise _fail("food")
        key_text = data["food_key"] if isinstance(data.get("food_key"), str) else ""
        key_parts = key_text.split("|")
        out = len(key_parts) > 1 and key_parts[-1].strip().lower() == "out"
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
            **_vessel(data),
            "food_key": _food_key({"food_key": key_parts[0]}),
            "visual": "|".join(key_parts[1:-1] if out else key_parts[1:]).strip()[:120],
            "eating_out": out,
            **_scale(data),
        }


PHOTO_TEXT_PROMPTS = {
    "shopping": (
        "List the products in the photo that should go on a German shopping list. Use German "
        "product names separated by commas, with no quantities unless they are visible on the pack."
    ),
    "inventory": (
        "List the food items in the photo with their quantities in the inventory format "
        '"name: quantity". The quantity is a number plus g, kg, ml, l or Stück, with a German '
        'decimal comma, for example "Eier: 6 Stück, Milch: 1,5 l". Separate items with commas.'
    ),
    "weight": (
        "Read the number on the display of the bathroom scale in kilograms. Give only the number "
        'in `text`. If the number is not readable, `text` is "not readable".'
    ),
}


def _grams(data: dict[str, Any], key: str) -> float | None:
    value = _non_negative(data, key)
    return None if value is None else round(value, 1)


def _non_negative(data: dict[str, Any], key: str) -> float | None:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    return float(value)


def _number_of(text: str, minimum_exclusive: bool) -> float | None:
    """A number from a packed field; None for text, '?' or a value that is not usable."""
    try:
        value = float(text)
    except ValueError:
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return value if value > 0 or (value == 0 and not minimum_exclusive) else None


def _scale(data: dict[str, Any]) -> dict[str, Any]:
    """Parse '', 'empty|grams' or 'food|grams|kcal per 100 g|dish grams[|unsure]'."""
    text = data.get("scale")
    parts = [p.strip() for p in text.split("|")] if isinstance(text, str) else [""]
    scene = {"empty": "empty_vessel_on_scale", "food": "food_on_scale"}.get(parts[0].lower(), "food")
    rest = parts[1:] + ["", "", ""]
    result: dict[str, Any] = {
        "scene": scene,
        "scale_g": _number_of(rest[0], True) if scene != "food" else None,
        "kcal_per_100g": _number_of(rest[1], True) if scene == "food_on_scale" else None,
        "empty_dish_g": _number_of(rest[2], False) if scene == "food_on_scale" else None,
        "scale_uncertain": scene != "food" and "unsure" in (p.lower() for p in parts[1:]),
    }
    return result


def _vessel(data: dict[str, Any]) -> dict[str, Any]:
    """Parse '', a known id or 'new|type|description'."""
    text = data.get("vessel")
    text = text.strip() if isinstance(text, str) else ""
    if text.lower().startswith("new|"):
        _, kind, description = (text.split("|", 2) + ["", ""])[:3]
        kind, description = kind.strip().lower(), description.strip()
        new = {"type": kind, "description": description[:DESCRIPTION_MAX]} if kind in VESSEL_TYPES and description else None
        return {"vessel_id": None, "new_vessel": new}
    return {"vessel_id": text or None, "new_vessel": None}


def _attachment(media_id: str) -> dict[str, str]:
    return {
        "media_content_id": media_id,
        "media_content_type": mimetypes.guess_type(media_id)[0] or "image/jpeg",
    }
