"""Meal ideas for lunch and dinner: the windows, the prompt lines, parsing and the sentences. Pure functions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from difflib import SequenceMatcher
import re
from typing import Any

from homeassistant.util import dt as dt_util

from .const import COLORS, DINNER_SHARE, LUNCH_SHARE, MEAL_BAND_PERCENT, MEAL_FLOOR_KCAL, MEAL_OVERSHOOT, MEAL_WINDOWS
from .feedback import _kcal, spoken_text
from .meals import is_drink

SOURCES = ("planned", "week", "stock", "takeout")
LABELS = {"lunch": "For lunch", "dinner": "For dinner", "snack": "As a snack"}
LEADS = {"planned": "the planned ", "week": "this week's "}
SPOKEN_MODS = 2
TITLE_RATIO = 0.75
NO_NEEDS = frozenset({"", "none", "no", "-", "n/a", "nothing"})
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def meal_at(now: datetime) -> str:
    """lunch (11:00 to 14:59), dinner (17:00 to 21:59) or snack."""
    hour = dt_util.as_local(now).hour
    return next((meal for meal, (first, last) in MEAL_WINDOWS.items() if first <= hour <= last), "snack")


def has_entry(entries: Sequence[Mapping[str, Any]], meal: str) -> bool:
    """Whether a food (not a drink) was logged inside the window of the meal."""
    window = MEAL_WINDOWS.get(meal)
    if window is None:
        return False
    return any(
        window[0] <= dt_util.as_local(dt_util.parse_datetime(e["ts"])).hour <= window[1]  # type: ignore[arg-type]
        for e in entries
        if not is_drink(e)
    )


def plan_lines(planned: Sequence[Mapping[str, Any]]) -> list[str]:
    """"Title (today): 450 kcal, 22 g protein, 50 g carbs per serving" for the prompt."""
    lines = []
    for meal in planned:
        if meal.get("kcal") is None:
            lines.append(f"{meal['title']} ({meal['when']}): nutrition not estimated yet")
            continue
        parts = [f"{meal['kcal']} kcal"]
        parts += [f"{meal[key]:g} g {name}" for key, name in (("protein_g", "protein"), ("carbs_g", "carbs")) if meal.get(key) is not None]
        lines.append(f"{meal['title']} ({meal['when']}): {', '.join(parts)} per serving")
    return lines


def _number(text: str) -> float | None:
    found = _NUMBER.search(text)
    return float(found[0].replace(",", ".")) if found else None


def meal_target(meal: str, day_mid: int, to_mid: int) -> tuple[int, int, int]:
    """(target, low, high) kcal for one meal: a share of the day's middle, floored, never above what is left."""
    share = DINNER_SHARE if meal == "dinner" else LUNCH_SHARE
    to_mid = max(to_mid, 0)
    target = min(max(round(share * day_mid), MEAL_FLOOR_KCAL), to_mid)
    return target, (target * (100 - MEAL_BAND_PERCENT) + 50) // 100, (target * (100 + MEAL_BAND_PERCENT) + 50) // 100


def parse(texts: Sequence[object], takeout: bool = False, limit: int | None = None, quick: bool = False) -> list[dict[str, Any]]:
    """Ideas from "title|source|modifications;...|kcal|protein_g|color|needs"; broken ones are dropped.

    With a limit, ideas above 1.5 times it are dropped too, unless that would leave none.
    A quick meal (dinner) drops planned and week recipes.
    """
    ideas = []
    for text in texts:
        if not isinstance(text, str):
            continue
        parts = [p.strip() for p in text.split("|")] + [""] * 7
        title = parts[0]
        kcal = _number(parts[3])
        if not title or kcal is None:
            continue
        source = parts[1].lower() if parts[1].lower() in SOURCES else "stock"
        if source == "takeout" and not takeout or quick and source in ("planned", "week"):
            continue
        protein = _number(parts[4])
        needs = re.sub(r"^needs:?\s*", "", parts[6], flags=re.I).strip()
        ideas.append({
            "title": title, "source": source,
            "modifications": [m.strip() for m in parts[2].split(";") if m.strip()],
            "kcal": round(kcal), "protein_g": round(protein) if protein is not None else 0,
            "color": parts[5].lower() if parts[5].lower() in COLORS else "yellow",
            "needs": "" if needs.lower() in NO_NEEDS else needs,
        })
    if limit:
        fitting = [i for i in ideas if i["kcal"] <= MEAL_OVERSHOOT * limit]
        return fitting or ideas
    return ideas


def plain_titles(ideas: Sequence[Mapping[str, Any]], titles: Sequence[str], today: str = "") -> list[dict[str, Any]]:
    """Planned and week ideas get the recipe title when the AI title starts with it or is close to it.

    An idea is planned only when its title is today's recipe; any other recipe is a week idea."""
    result = []
    for idea in ideas:
        title = idea["title"]
        if idea["source"] in ("planned", "week"):
            low = title.lower()
            match = next((t for t in sorted(titles, key=len, reverse=True) if low.startswith(t.lower())), None)
            if match is None:
                best = max(titles, key=lambda t: SequenceMatcher(None, low, t.lower()).ratio(), default=None)
                if best and SequenceMatcher(None, low, best.lower()).ratio() >= TITLE_RATIO:
                    match = best
            title = match or title
            source = "planned" if title.lower() == today.lower() and today else "week"
        else:
            source = idea["source"]
        result.append({**idea, "title": title, "source": source})
    return result


def join(parts: Sequence[str]) -> str:
    """"a", "a and b", "a, b and c"."""
    if len(parts) < 2:
        return "".join(parts)
    return f"{', '.join(parts[:-1])} and {parts[-1]}"


def _spoken_mods(idea: Mapping[str, Any]) -> list[str]:
    """At most two modifications for the ear: parenthetical notes removed, units spelled out."""
    mods = (spoken_text(re.sub(r"\s*\([^)]*\)", "", m)) for m in idea["modifications"])
    return [m for m in mods if m][:SPOKEN_MODS]


def _sentence(idea: Mapping[str, Any]) -> str:
    """"the planned Title: mod and mod, about N kilocalories." (takeout: "takeout, Title, tip, ...")."""
    mods = _spoken_mods(idea)
    title = spoken_text(idea["title"])
    if idea["source"] == "takeout":
        return ", ".join(["takeout", title, *mods, f"about {_kcal(idea['kcal'])}"]) + "."
    text = LEADS.get(idea["source"], "") + title
    text += (f": {join(mods)}" if mods else "") + f", about {_kcal(idea['kcal'])}"
    if idea["needs"]:
        text += f", if you buy {spoken_text(idea['needs'])}"
    return text + "."


def speech(meal: str, ideas: Sequence[Mapping[str, Any]], limit: int = 2) -> str:
    """Short sentences, at most two ideas: For dinner, the planned lentil curry: half the rice, about 650 kilocalories."""
    if not ideas:
        return ""
    sentences = [_sentence(i) for i in ideas[:limit]]
    glue = ":" if ideas[0]["source"] == "takeout" else ","
    return " ".join([f"{LABELS[meal]}{glue} {sentences[0]}"] + [f"Or {s}" for s in sentences[1:]])


def context_text(meal: str, ideas: Sequence[Mapping[str, Any]]) -> str:
    """"dinner: Title (mod, mod), about 650 kcal; ..." with the units as written."""
    parts = []
    for idea in ideas[:2]:
        text = idea["title"] + (f" ({', '.join(idea['modifications'])})" if idea["modifications"] else "")
        text += f", about {idea['kcal']} kcal"
        parts.append(text + (f" (needs {idea['needs']})" if idea["needs"] else ""))
    return f"{meal}: {'; '.join(parts)}" if parts else ""


def my_portion(ideas: Sequence[Mapping[str, Any]]) -> tuple[str, int] | None:
    """The modifications and kcal of the idea for the planned meal itself."""
    idea = next((i for i in ideas if i["source"] == "planned"), None)
    return (join(idea["modifications"]) or "as planned", idea["kcal"]) if idea else None
