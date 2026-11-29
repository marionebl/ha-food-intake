"""Food identity: the canonical key of a food and the catalog matching. Pure functions."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
import re
from typing import Any

STOP_WORDS = frozenset(
    "a an the of with and or in on some plain fresh diced sliced chopped grated cooked raw "
    "ceramic glass cup mug bottle bowl plate piece slice portion".split()
)
ALIASES_MAX = 30
PROMPT_KEYS = 40


def clean_key(text: str) -> str:
    """Lowercase with single spaces."""
    return " ".join(text.lower().split())


def _singular(word: str) -> str:
    if len(word) > 4 and word.endswith("ries"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith(("ches", "shes", "xes", "sses", "oes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def base_key(name: str) -> str:
    """The base food of a name without the AI: no punctuation, stop words or plurals."""
    words = re.sub(r"[^\w\s]", " ", name.lower()).split()
    kept = [_singular(w) for w in words if w not in STOP_WORDS]
    return " ".join(kept) if kept else " ".join(words)


def _exact(text: str, catalog: Mapping[str, Mapping[str, Any]]) -> str | None:
    if text in catalog:
        return text
    return next((key for key, item in catalog.items() if text in item["aliases"]), None)


def match_key(candidate: str, catalog: Mapping[str, Mapping[str, Any]]) -> str:
    """Key, then alias, then the normalised string; otherwise the candidate is a new key."""
    cleaned = clean_key(candidate)
    if found := _exact(cleaned, catalog):
        return found
    norm = base_key(cleaned)
    for key, item in catalog.items():
        if norm in {base_key(key), *(base_key(alias) for alias in item["aliases"])}:
            return key
    return cleaned


def resolve(
    ai_key: str | None, food: str, catalog: Mapping[str, Mapping[str, Any]]
) -> str:
    """The key of an entry: the AI's key if given, else from the name; matched to the catalog."""
    if ai_key:
        return match_key(ai_key, catalog)
    return _exact(clean_key(food), catalog) or match_key(base_key(food), catalog)


def register(catalog: dict[str, dict[str, Any]], key: str, food: str) -> None:
    """Make the key known and remember the display name as an alias."""
    item = catalog.setdefault(key, {"aliases": []})
    alias = clean_key(food)
    if alias != key and alias not in item["aliases"]:
        item["aliases"] = [*item["aliases"], alias][-ALIASES_MAX:]


def prompt_text(catalog: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> str:
    """The most used keys for the estimate prompt; empty without any."""
    counts = Counter(e.get("food_key") for e in entries)
    keys = sorted((k for k in catalog if counts[k]), key=lambda k: (-counts[k], k))[:PROMPT_KEYS]
    if not keys:
        return ""
    return "Known food keys (reuse one when it fits): " + ", ".join(keys)
