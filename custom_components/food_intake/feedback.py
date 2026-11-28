"""Supportive feedback texts. Deterministic templates, no judgement words."""

from __future__ import annotations

from typing import Any
import zlib

TEMPLATES = {
    "log_left": "Logged: {food}, {qty}{kcal} kcal{src}. You have {remaining} kcal left today.",
    "log_above": (
        "Logged: {food}, {qty}{kcal} kcal{src}. You're {over} kcal above today's budget. "
        "One day is just one data point; your trend counts."
    ),
    "status_empty": "Nothing logged yet today. Your budget is {budget} kcal.",
    "status_left": "You've had {eaten} kcal so far and have {remaining} kcal left today.",
    "status_above": (
        "You've had {eaten} kcal so far and you're {over} kcal above today's budget. "
        "One day is just one data point; your trend counts."
    ),
    "activity": "Your budget today is {budget} kcal, including {bonus} kcal from your activity.",
    "target": "You're at your target weight; the budget now keeps it steady.",
    "orange_hint": (
        "A green-heavy next meal fills you up for fewer calories."
    ),
    "green_1": "Nice green pick, that fills you up for few calories.",
    "green_2": "Green choice, well done.",
    "green_3": "Lovely, green foods keep you full for fewer calories.",
    "green_4": "A green meal like this one works in your favour today.",
    "green_5": "Great pick, plenty of volume for few calories.",
    "swap_habit": "Next time, {food} (about {kcal} kcal) is a lighter swap you already like.",
    "swap_ai": "A lighter swap next time: {swap}.",
    "suggestion": "An idea that fits: {food} (about {kcal} kcal).",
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


def _core(key_left: str, key_above: str, status: dict[str, Any], **fields: Any) -> str:
    remaining = status["remaining"]
    if remaining >= 0:
        return TEMPLATES[key_left].format(remaining=remaining, **fields)
    return TEMPLATES[key_above].format(over=-remaining, **fields)


def log_speech(
    entry: dict[str, Any], status: dict[str, Any], swap: dict[str, Any] | None = None
) -> str:
    """Reply after logging an entry.

    swap is {"food", "typical_kcal"} from his habits or {"text"} from the AI.
    """
    from_db = entry.get("source_db") == "openfoodfacts"
    parts = [
        _core(
            "log_left", "log_above", status, food=entry["food"], kcal=entry["kcal"],
            qty=f"{entry['amount']:g} {entry['unit']}, " if from_db else "",
            src=" (Open Food Facts)" if from_db else "",
        )
    ]
    color = entry["color"]
    if color == "green":
        parts.append(TEMPLATES[green_key(entry["id"])])
    elif color == "orange" and swap:
        if "text" in swap:
            parts.append(TEMPLATES["swap_ai"].format(swap=swap["text"]))
        else:
            parts.append(TEMPLATES["swap_habit"].format(food=swap["food"], kcal=swap["typical_kcal"]))
    if color != "green" and not (color == "orange" and swap) and _orange_heavy(status):
        parts.append(TEMPLATES["orange_hint"])
    return " ".join(parts)


def status_speech(status: dict[str, Any]) -> str:
    """Spoken summary of the day."""
    bonus = status.get("activity_bonus", 0)
    activity = TEMPLATES["activity"].format(budget=status["budget"], bonus=bonus)
    if status["eaten"] == 0:
        empty = (
            f"Nothing logged yet today. {activity}"
            if bonus > 0
            else TEMPLATES["status_empty"].format(budget=status["budget"])
        )
        return f"{empty} {TEMPLATES['target']}" if status.get("target_reached") else empty
    parts = [_core("status_left", "status_above", status, eaten=status["eaten"])]
    if bonus > 0:
        parts.append(activity)
    if _orange_heavy(status):
        parts.append(TEMPLATES["orange_hint"])
    if status.get("target_reached"):
        parts.append(TEMPLATES["target"])
    if status["suggestions"]:
        top = status["suggestions"][0]
        parts.append(TEMPLATES["suggestion"].format(food=top["food"], kcal=top["typical_kcal"]))
    return " ".join(parts)
