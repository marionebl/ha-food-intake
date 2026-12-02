"""Supportive feedback texts. Deterministic templates, no judgement words."""

from __future__ import annotations

from typing import Any
import re
import zlib

from .const import DEFAULT_WATER_GOAL_ML, LOW_KCAL_DRINK

TEMPLATES = {
    "log": "Logged: {food}, {qty}{kcal}{src}.",
    "left": "{kcal} left today.",
    "last_takeout": "That was your takeout for this week.",
    "over": "You're {kcal} over today.",
    "status_fast": "Today is your fasting day.",
    "status_sick": "Today is a sick day. Eat and drink what feels right.",
    "orange_hint": (
        "A green-heavy next meal fills you up for fewer calories."
    ),
    "green_1": "Nice green pick, that fills you up for few calories.",
    "green_2": "Green choice, well done.",
    "green_3": "Lovely, green foods keep you full for fewer calories.",
    "green_4": "A green meal like this one works in your favour today.",
    "green_5": "Great pick, plenty of volume for few calories.",
    "swap_habit": "Next time, {food} (about {kcal}) is a lighter swap you already like.",
    "swap_ai": "A lighter swap next time: {swap}.",
    "water_today": "{liters} of water today.",
    "log_drink": "Logged: {food}, {qty}.",
    "water_to_go": "{liters} of water today, about {left} to go.",
    "water_reached": "{liters} of water today. You reached your water goal.",
    "nudge_last": "Your last drink was at {time}. A glass of water would go well with this.",
    "nudge_none": "Nothing to drink logged today yet. A glass of water would go well with this.",
    "suggestion": "An idea that fits: {food} (about {kcal}).",
}

GREEN_KEYS = tuple(f"green_{n}" for n in range(1, 6))


def green_key(entry_id: str) -> str:
    """Template key for an entry; stable for the same id."""
    return GREEN_KEYS[zlib.crc32(entry_id.encode()) % len(GREEN_KEYS)]


def orange_heavy(colors: dict[str, float], eaten: float) -> bool:
    """True when at least half of today's kcal are orange."""
    return eaten > 0 and colors.get("orange", 0) * 2 >= eaten


def _orange_heavy(status: dict[str, Any]) -> bool:
    return orange_heavy(status["colors"], status["eaten"])


SPOKEN_UNITS = {
    "kcal": ("kilocalorie", "kilocalories"),
    "g": ("gram", "grams"),
    "kg": ("kilogram", "kilograms"),
    "ml": ("millilitre", "millilitres"),
    "l": ("litre", "litres"),
    "pcs": ("piece", "pieces"),
    "pc": ("piece", "pieces"),
}


def spoken_unit(amount: float, unit: str) -> str:
    """A unit as words for text to speech; singular for 1. Units that are words stay as they are."""
    words = SPOKEN_UNITS.get(unit.strip().lower())
    if words is None:
        return unit
    return words[0] if amount == 1 else words[1]


def spoken_text(text: str) -> str:
    """Free text with unit shorthands and symbols spelled out for text to speech."""
    shorthand = "|".join(sorted(SPOKEN_UNITS, key=len, reverse=True))
    text = re.sub(
        rf"(\d+(?:[.,]\d+)?)\s*({shorthand})\b",
        lambda m: f"{m[1]} {spoken_unit(float(m[1].replace(',', '.')), m[2])}",
        text,
    )
    text = re.sub(rf"\b({shorthand})\b", lambda m: SPOKEN_UNITS[m[1]][1], text)
    return " ".join(text.replace("%", " percent").replace("/", " ").split())


def _kcal(amount: int) -> str:
    return f"{amount:,} {spoken_unit(amount, 'kcal')}"


def _ml(amount: int) -> str:
    return f"{amount:,} {spoken_unit(amount, 'ml')}"


def _left(status: dict[str, Any]) -> str:
    """What is left of the day's budget, or how far over it is."""
    remaining = status["remaining"]
    if remaining < 0:
        return TEMPLATES["over"].format(kcal=_kcal(-remaining))
    return TEMPLATES["left"].format(kcal=_kcal(remaining))


def meal_speech(name: str, count: int, kcal: int, water_ml: int, status: dict[str, Any]) -> str:
    """Reply after logging a standard meal as one step."""
    parts = [f"Logged {name}: {count} {'food' if count == 1 else 'foods'}, {_kcal(kcal)}."]
    if not status.get("sick_day") and not status.get("fast_day"):
        parts.append(_left(status))
    if water_ml > 0:
        parts.append(TEMPLATES["water_today"].format(liters=_liters(status)))
    return " ".join(parts)


DISCARDED = "Okay, not logged."


def weight_question(label: str, grams: int) -> str:
    """Ask whether an empty dish's scale reading should be saved as its weight."""
    return (
        f"This is your {label}, empty, {grams:,} {spoken_unit(grams, 'g')} on the scale. "
        "Shall I save that as its weight?"
    )


def weight_saved(label: str, grams: int) -> str:
    return f"Saved. Your {label}, weighs {grams:,} {spoken_unit(grams, 'g')} empty."


def unsure_question(proposal: dict[str, Any]) -> str:
    """Ask what the food is when the AI is not sure."""
    return (
        f"I'm not sure what this is. It might be {proposal['food']}, "
        f"about {_kcal(proposal['kcal'])}. What is it?"
    )


def pending_question(proposal: dict[str, Any]) -> str:
    """Ask whether a photo proposal should be logged."""
    if proposal.get("kind") == "vessel_weight":
        return weight_question(proposal["food"], proposal["empty_g"])
    water = proposal.get("water_ml", 0)
    amounts = f"about {_kcal(proposal['kcal'])}"
    if water > 0:
        amounts += f" and {_ml(water)} of water"
    amount, unit = proposal["amount"], proposal["unit"]
    scale = proposal.get("scale")
    check = " The scale was hard to read, please check." if scale and scale.get("uncertain") else ""
    if scale and scale["assumed"]:
        return (
            f"This looks like {proposal['food']}, about {amount:g} {spoken_unit(amount, unit)} of food, "
            f"assuming the {scale['dish']} weighs about {scale['empty_g']:,} "
            f"{spoken_unit(scale['empty_g'], 'g')}, {amounts}.{check} Shall I log it?"
        )
    return (
        f"This looks like {proposal['food']}, {amount:g} {spoken_unit(amount, unit)}, "
        f"{amounts}.{check} Shall I log it?"
    )


def _list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def protein_speech(low: int, amounts: list[dict[str, Any]]) -> str:
    """What the week's low-protein meals need, as a question about the shopping list."""
    if not low:
        return "All meals this week have enough protein."
    lead = f"This week {low} {'meal is' if low == 1 else 'meals are'} low in protein"
    if not amounts:
        return f"{lead}, and the add-ons are already in stock or on the list."
    parts = [
        f"{a['amount']:g} {'egg' if a['amount'] == 1 else 'eggs'}" if a["unit"] == "pcs"
        else f"{a['amount']:g} {spoken_unit(a['amount'], 'g')} of {a['name']}"
        for a in amounts
    ]
    return f"{lead}. I'd add {_list(parts)} to the shopping list. Shall I?"


def _duration(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    text = f"{hours} {'hour' if hours == 1 else 'hours'}"
    return f"{text} {rest} minutes" if rest else text


def _effort(minutes: int, noun: str) -> str:
    # Minutes are multiples of 5, so "a" is always right before the number.
    return f"a {minutes}-minute {noun}" if minutes < 60 else f"a {noun} of {_duration(minutes)}"


def activity_speech(hint: dict[str, Any], tomorrow: bool = False) -> str:
    """What the excess kilocalories cost in walking or cycling time."""
    excess = hint["excess"]
    if hint["kind"] == "overshoot":
        lead = f"You're {_kcal(excess)} over your range."
    else:
        lead = f"At your usual pace you'd end about {_kcal(excess)} over your range."
    walk = _effort(hint["walk_minutes"], "walk")
    bike = _effort(hint["bike_minutes"], "bike ride")
    when = " tomorrow morning" if tomorrow else ""
    return f"{lead} That's about {walk} or {bike}{when}."


def nudge_text(last_drink: str | None) -> str:
    """Drink reminder; last_drink is the HH:MM of the last drink today."""
    if last_drink is None:
        return TEMPLATES["nudge_none"]
    return TEMPLATES["nudge_last"].format(time=last_drink)


def log_speech(
    entry: dict[str, Any],
    status: dict[str, Any],
    swap: dict[str, Any] | None = None,
    nudge: str | None = None,
    hint: dict[str, Any] | None = None,
    tomorrow: bool = False,
    snack: str = "",
    last_takeout: bool = False,
) -> str:
    """Reply after logging an entry.

    swap is {"food", "typical_kcal"} from his habits or {"text"} from the AI.
    """
    water = entry.get("water_ml", 0)
    liters = TEMPLATES["water_today"].format(liters=_liters(status))
    if water > 0 and entry["kcal"] <= LOW_KCAL_DRINK:
        return _drink_speech(entry, status)
    from_db = entry.get("source_db") == "openfoodfacts"
    fields = {
        "food": entry["food"],
        "kcal": _kcal(entry["kcal"]),
        "qty": f"{entry['amount']:g} {spoken_unit(entry['amount'], entry['unit'])}, " if from_db else "",
        "src": " (Open Food Facts)" if from_db else "",
    }
    parts = [TEMPLATES["log"].format(**fields)]
    if status.get("sick_day"):
        # A sick day gets no left sentence, colour line, hint or idea; the drink lines stay.
        if water > 0:
            parts.append(liters)
        if nudge:
            parts.append(nudge)
        if last_takeout:
            parts.append(TEMPLATES["last_takeout"])
        return " ".join(parts)
    if not status.get("fast_day"):
        parts.append(_left(status))
    color = entry["color"]
    if color == "green":
        parts.append(TEMPLATES[green_key(entry["id"])])
    elif color == "orange" and swap:
        if "text" in swap:
            parts.append(TEMPLATES["swap_ai"].format(swap=swap["text"]))
        else:
            parts.append(TEMPLATES["swap_habit"].format(food=swap["food"], kcal=_kcal(swap["typical_kcal"])))
    if (
        color != "green"
        and not (color == "orange" and swap)
        and not status.get("fast_day")
        and _orange_heavy(status)
    ):
        parts.append(TEMPLATES["orange_hint"])
    if water > 0:
        parts.append(liters)
    if hint:
        parts.append(activity_speech(hint, tomorrow))
    if nudge:
        parts.append(nudge)
    if snack:
        parts.append(snack)
    if last_takeout:
        parts.append(TEMPLATES["last_takeout"])
    return " ".join(parts)


def _litres_text(milliliters: int) -> str:
    liters = round(milliliters / 1000, 1)
    return f"{liters:.1f} {spoken_unit(liters, 'l')}"


def _drink_speech(entry: dict[str, Any], status: dict[str, Any]) -> str:
    """Only the drink and the water so far: no kcal, range, colour or nudge lines."""
    amount = entry["amount"]
    first = TEMPLATES["log_drink"].format(
        food=entry["food"], qty=f"{amount:g} {spoken_unit(amount, entry['unit'])}"
    )
    water = status.get("water_ml", 0)
    left = status.get("water_left_ml")
    if left is None:
        left = max(0, status.get("water_goal_ml", DEFAULT_WATER_GOAL_ML) - water)
    if left == 0:
        second = TEMPLATES["water_reached"].format(liters=_litres_text(water))
    else:
        second = TEMPLATES["water_to_go"].format(liters=_litres_text(water), left=_litres_text(left))
    return f"{first} {second}"


def _liters(status: dict[str, Any]) -> str:
    return _litres_text(status.get("water_ml", 0))


def status_speech(status: dict[str, Any], tomorrow: bool = False, snack: str = "") -> str:
    """What is left today, plus the activity hint or else the first food suggestion."""
    if status.get("sick_day"):
        return TEMPLATES["status_sick"]
    if status.get("fast_day"):
        return TEMPLATES["status_fast"]
    parts = [_left(status)]
    if status.get("activity_hint"):
        parts.append(activity_speech(status["activity_hint"], tomorrow))
    elif status["suggestions"]:
        top = status["suggestions"][0]
        parts.append(TEMPLATES["suggestion"].format(food=top["food"], kcal=_kcal(top["typical_kcal"])))
    if snack:
        parts.append(snack)
    return " ".join(parts)
