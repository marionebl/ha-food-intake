"""Supportive feedback texts. Deterministic templates, no judgement words."""

from __future__ import annotations

from typing import Any
import zlib

from .const import DEFAULT_WATER_GOAL_ML, LOW_KCAL_DRINK

TEMPLATES = {
    "log_room": "Logged: {food}, {qty}{kcal}{src}. Room for {low} to {high} more today.",
    "log_in": "Logged: {food}, {qty}{kcal}{src}. That puts you in your range for today.",
    "log_above": (
        "Logged: {food}, {qty}{kcal}{src}. You're {over} above your range. "
        "One day is just one data point; your trend counts."
    ),
    "log_fast": "Logged: {food}, {qty}{kcal}{src}.",
    "status_fast": "Today is your fasting day.",
    "status_fast_eaten": "You've had {eaten} so far.",
    "status_empty": "Nothing logged yet today. Your budget is {budget}.",
    "status_room": (
        "You've had {eaten} so far. You have room for {low} to {high} more today."
    ),
    "status_in": "You've had {eaten} so far. You're in your range for today.",
    "status_above": (
        "You've had {eaten} so far. You're {over} above your range. "
        "One day is just one data point; your trend counts."
    ),
    "activity": "Your budget today is {budget}, including {bonus} from your activity.",
    "target": "You're at your target weight; the budget now keeps it steady.",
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


def _kcal(amount: int) -> str:
    return f"{amount} {spoken_unit(amount, 'kcal')}"


def _ml(amount: int) -> str:
    return f"{amount} {spoken_unit(amount, 'ml')}"


def _core(prefix: str, status: dict[str, Any], **fields: Any) -> str:
    """The sentence for the position in the range; prefix is "log" or "status"."""
    key = {"below": "room", "in": "in", "above": "above"}[status["range_position"]]
    return TEMPLATES[f"{prefix}_{key}"].format(
        low=status["to_range_low"],
        high=_kcal(status["to_range_high"]),
        over=_kcal(status["eaten"] - status["range_high"]),
        **fields,
    )


DISCARDED = "Okay, not logged."


def pending_question(proposal: dict[str, Any]) -> str:
    """Ask whether a photo proposal should be logged."""
    water = proposal.get("water_ml", 0)
    amounts = f"about {_kcal(proposal['kcal'])}"
    if water > 0:
        amounts += f" and {_ml(water)} of water"
    amount, unit = proposal["amount"], proposal["unit"]
    return (
        f"This looks like {proposal['food']}, {amount:g} {spoken_unit(amount, unit)}, "
        f"{amounts}. Shall I log it?"
    )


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
    parts = [
        TEMPLATES["log_fast"].format(**fields)
        if status.get("fast_day")
        else _core("log", status, **fields)
    ]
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
    return " ".join(parts)


def _litres_text(milliliters: int) -> str:
    liters = milliliters / 1000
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
    liters = status.get("water_ml", 0) / 1000
    return f"{liters:.1f} {spoken_unit(liters, 'l')}"


def status_speech(status: dict[str, Any]) -> str:
    """Spoken summary of the day."""
    text = _status_core(status)
    if status.get("water_ml", 0) > 0:
        text += " " + TEMPLATES["water_today"].format(liters=_liters(status))
    return text


def _status_core(status: dict[str, Any]) -> str:
    if status.get("fast_day"):
        parts = [TEMPLATES["status_fast"]]
        if status["eaten"] > 0:
            parts.append(TEMPLATES["status_fast_eaten"].format(eaten=_kcal(status["eaten"])))
        if status.get("target_reached"):
            parts.append(TEMPLATES["target"])
        return " ".join(parts)
    bonus = status.get("activity_bonus", 0)
    activity = TEMPLATES["activity"].format(budget=_kcal(status["budget"]), bonus=_kcal(bonus))
    if status["eaten"] == 0:
        empty = (
            f"Nothing logged yet today. {activity}"
            if bonus > 0
            else TEMPLATES["status_empty"].format(budget=_kcal(status["budget"]))
        )
        return f"{empty} {TEMPLATES['target']}" if status.get("target_reached") else empty
    parts = [_core("status", status, eaten=_kcal(status["eaten"]))]
    if bonus > 0:
        parts.append(activity)
    if _orange_heavy(status):
        parts.append(TEMPLATES["orange_hint"])
    if status.get("target_reached"):
        parts.append(TEMPLATES["target"])
    if status["suggestions"]:
        top = status["suggestions"][0]
        parts.append(TEMPLATES["suggestion"].format(food=top["food"], kcal=_kcal(top["typical_kcal"])))
    return " ".join(parts)
