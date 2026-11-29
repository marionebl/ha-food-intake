"""Tests for recipe matching and the shapes of preperoni responses."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from homeassistant.util import dt as dt_util

from custom_components.food_intake.recipes import (
    UnexpectedShape,
    match_recipe,
    parse_recipe,
    parse_search,
    prompt_titles,
)

RECIPES = [
    {"id": "r1", "title": "Lentil Curry", "ingredients": ["lentils"], "servings": 4},
    {"id": "r2", "title": "Pumpkin Soup", "ingredients": ["pumpkin"], "servings": 2},
]


def test_match_is_case_insensitive() -> None:
    assert match_recipe("lentil curry", RECIPES)["id"] == "r1"


def test_match_tolerates_small_differences() -> None:
    assert match_recipe("Lentil curries", RECIPES)["id"] == "r1"


def test_no_match_below_ratio() -> None:
    assert match_recipe("pizza", RECIPES) is None


def test_best_match_wins() -> None:
    recipes = [{"id": "a", "title": "Pumpkin Soup Deluxe"}, {"id": "b", "title": "Pumpkin Soup"}]
    assert match_recipe("pumpkin soup", recipes)["id"] == "b"


def test_match_in_empty_list() -> None:
    assert match_recipe("anything", []) is None


def _entries(*recipe_ids: str | None) -> list[dict]:
    """Entries oldest first, one per id, an hour apart."""
    start = datetime(2026, 10, 1, tzinfo=dt_util.UTC)
    return [
        {"recipe_id": rid, "food": f"food {rid}", "ts": (start + timedelta(hours=i)).isoformat()}
        for i, rid in enumerate(recipe_ids)
    ]


def test_titles_are_recent_recipes_newest_first() -> None:
    titles = prompt_titles(_entries("r1", "r3", None, "r1"), {"r1": "Recipe 1", "r3": "Recipe 3"}, None)
    assert titles == ["Recipe 1", "Recipe 3"]


def test_todays_meal_comes_first_without_duplicates() -> None:
    cache = {"r1": "Recipe 1", "r2": "Recipe 2"}
    assert prompt_titles(_entries("r1", "r2"), cache, "Recipe 1") == ["Recipe 1", "Recipe 2"]
    assert prompt_titles(_entries("r1"), cache, "recipe 9") == ["recipe 9", "Recipe 1"]


def test_title_falls_back_to_the_entry_food_name() -> None:
    assert prompt_titles(_entries("r1"), {}, None) == ["food r1"]


def test_at_most_30_distinct_recent_recipes() -> None:
    ids = [f"r{i}" for i in range(40)] + ["r0"]
    titles = prompt_titles(_entries(*ids), {f"r{i}": f"Recipe {i}" for i in range(40)}, None)
    assert len(titles) == 30 and len(set(titles)) == 30
    assert titles[:2] == ["Recipe 0", "Recipe 39"]


def test_no_recipes_no_titles() -> None:
    assert prompt_titles(_entries(None, None), {}, None) == []


def test_parse_search_accepts_recipes_results_and_a_top_level_list() -> None:
    item = {"id": "r1", "title": "Lentil Curry"}
    expected = [{"id": "r1", "title": "Lentil Curry", "servings": None, "ingredients": None, "tags": [], "photo": None}]
    assert parse_search({"recipes": [item]}) == expected
    assert parse_search({"results": [item]}) == expected
    assert parse_search([item]) == expected


def test_parse_search_accepts_name_instead_of_title_and_numeric_ids() -> None:
    assert parse_search({"recipes": [{"id": 7, "name": "Soup"}]})[0] == {
        "id": "7", "title": "Soup", "servings": None, "ingredients": None, "tags": [], "photo": None,
    }


def test_parse_search_skips_items_without_id_or_title() -> None:
    assert [r["id"] for r in parse_search({"recipes": [{"id": "a"}, {"title": "x"}, "junk", {"id": "b", "title": "B"}]})] == ["b"]


def test_parse_search_rejects_unknown_shapes_naming_the_keys() -> None:
    with pytest.raises(UnexpectedShape, match="hits"):
        parse_search({"hits": [], "total": 0})
    with pytest.raises(UnexpectedShape):
        parse_search("nonsense")


def test_parse_recipe_reads_recipe_key_or_top_level() -> None:
    full = {"id": "r1", "title": "Lentil Curry", "servings": 4, "ingredients": ["lentils"]}
    expected = {**full, "tags": [], "photo": None}
    assert parse_recipe({"recipe": full}) == expected
    assert parse_recipe(full) == expected


def test_parse_recipe_turns_ingredient_dicts_into_strings() -> None:
    parsed = parse_recipe({"id": "r1", "title": "T", "servings": "2", "ingredients": [
        "salt", {"name": "red lentils", "amount": 200, "unit": "g"}, {"name": "oil"}, {"foo": 1}, 5,
    ]})
    assert parsed["ingredients"] == ["salt", "200 g red lentils", "oil"]
    assert parsed["servings"] == 2.0


def test_parse_recipe_missing_servings_and_ingredients() -> None:
    parsed = parse_recipe({"id": "r1", "name": "T"})
    assert parsed["servings"] is None and parsed["ingredients"] is None


def test_parse_recipe_rejects_unknown_shapes_naming_the_keys() -> None:
    with pytest.raises(UnexpectedShape, match="foo"):
        parse_recipe({"foo": 1})
