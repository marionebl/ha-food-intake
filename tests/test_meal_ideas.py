"""Meal ideas for lunch and dinner from the plan and the stock: window, cache, prompt, speech, priority."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.food_intake import mealideas

from .conftest import PLAN, SHORTHAND, FakeAI, FakePlan, FakePreperoni, Lists, call, local, set_today
from .test_protein_plan import seed

pytestmark = pytest.mark.usefixtures("setup")

LUNCH = "2026-11-28 12:00:00+01:00"  # a Saturday; the range is 1650 to 2000 without activity
DINNER = "2026-11-28 18:00:00+01:00"
PLANNED = "Linsencurry|planned|half the rice; 2 eggs on top|650|38|green|"
STOCK = "Skyr bowl|stock|200 g skyr; 40 g oats|450|35|yellow|needs: berries"
EGGS = "Eggs on bread|stock|3 eggs; 2 slices of bread|420|28|green|"
THIRD = "Omelette|stock|3 eggs; 50 g feta|500|32|green|"


def ideas(*texts: str) -> dict[str, str]:
    return {f"idea{n}": text for n, text in enumerate(texts, 1)}


@pytest.fixture
def home(hass: HomeAssistant, setup: Any, plan: FakePlan, preperoni: FakePreperoni, lists: Lists) -> Lists:
    """Today's meal r1 (a Saturday), r3 later in the week, r2 discarded; some stock."""
    set_today(hass, "Linsencurry", recipe_id="r1", title="Linsencurry", servings=4)
    seed(setup, preperoni, "r1", 22, kcal=450)
    seed(setup, preperoni, "r3", 8, kcal=380)
    lists.items["todo.vorrat"] = [
        {"summary": "Skyr", "description": "500 g", "status": "needs_action", "uid": "1"},
        {"summary": "Eier", "description": "6 Stück", "status": "needs_action", "uid": "2", "due": "2026-12-01"},
        {"summary": "Feta", "description": "200 g", "status": "needs_action", "uid": "3", "due": "2026-11-27"},
    ]
    return lists


async def eaten(hass: HomeAssistant, kcal: int, hour: int = 8) -> None:
    await call(hass, "log", food="breakfast", kcal=kcal, color="yellow", when=local(2026, 11, 28, hour, 0).isoformat())


async def status(hass: HomeAssistant) -> dict[str, Any]:
    return await call(hass, "status")  # type: ignore[return-value]


# --- the window -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("hour", "minute", "meal"),
    [
        (10, 59, "snack"), (11, 0, "lunch"), (14, 59, "lunch"), (15, 0, "snack"), (16, 59, "snack"),
        (17, 0, "dinner"), (21, 59, "dinner"), (22, 0, "snack"), (3, 0, "snack"),
    ],
)
def test_the_meal_follows_the_time_of_day(hour: int, minute: int, meal: str) -> None:
    assert mealideas.meal_at(local(2026, 11, 28, hour, minute)) == meal


@pytest.mark.parametrize(
    ("moment", "called"),
    [("10:59", False), ("11:00", True), ("14:59", True), ("15:00", False), ("16:59", False), ("17:00", True), ("21:59", True), ("22:00", False)],
)
async def test_status_asks_only_inside_the_lunch_and_dinner_windows(
    hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any, moment: str, called: bool
) -> None:
    await eaten(hass, 1500)  # close to the range: no evening snack in the way
    freezer.move_to(f"2026-11-28 {moment}:00+01:00")
    if called:
        ai.queue(ideas(PLANNED if moment < "15" else EGGS))  # dinner is a quick meal
    result = await status(hass)
    assert len(ai.tasks) == int(called)
    assert ("meal_ideas" in result) is called
    if not called:
        assert "For " not in result["speech"]


async def test_an_entry_inside_the_meal_window_means_no_idea(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    await eaten(hass, 300, hour=11)  # lunch already logged
    freezer.move_to(LUNCH)
    result = await status(hass)
    assert ai.tasks == [] and "meal_ideas" not in result


async def test_an_entry_outside_the_window_does_not_count(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    await eaten(hass, 300, hour=10)
    freezer.move_to(LUNCH)
    ai.queue(ideas(PLANNED))
    assert "meal_ideas" in await status(hass)


async def test_a_dinner_entry_does_not_stop_lunch_ideas_the_other_way_round(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    await eaten(hass, 600, hour=12)  # lunch is logged, dinner is not
    freezer.move_to(DINNER)
    ai.queue(ideas(EGGS))
    result = await status(hass)
    assert result["meal_ideas"][0]["meal"] == "dinner"


async def test_a_fast_day_a_past_day_and_an_empty_house_get_no_idea(
    hass: HomeAssistant, ai: FakeAI, home: Lists, setup: Any, freezer: Any
) -> None:
    freezer.move_to(LUNCH)
    assert "meal_ideas" not in await call(hass, "status", date="2026-11-27")
    home.items["todo.vorrat"] = []
    hass.states.async_set("sensor.preperoni_today", "unavailable")
    hass.states.async_remove("sensor.preperoni_week")
    assert "meal_ideas" not in await status(hass)  # no plan and no stock: nothing to suggest
    hass.config_entries.async_update_entry(setup, options={"fast_weekdays": ["sat"], "fast_start": "2026-11-01"})
    await hass.async_block_till_done()
    set_today(hass, "Linsencurry", recipe_id="r1", title="Linsencurry")
    assert (await status(hass))["fast_day"] is True
    assert ai.tasks == []


async def test_sensors_and_the_snapshot_never_ask(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any, setup: Any) -> None:
    freezer.move_to(DINNER)
    await setup.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert ai.tasks == []


# --- the cache ----------------------------------------------------------------------------------------------------------


async def test_one_ai_call_per_thirty_minutes(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(DINNER)
    ai.queue(ideas(EGGS), ideas(STOCK))
    first = await status(hass)
    second = await status(hass)
    assert len(ai.tasks) == 1 and second["meal_ideas"] == first["meal_ideas"]
    freezer.tick(timedelta(minutes=29))
    await status(hass)
    assert len(ai.tasks) == 1
    freezer.tick(timedelta(minutes=2))
    assert (await status(hass))["meal_ideas"][0]["title"] == "Skyr bowl"
    assert len(ai.tasks) == 2


async def test_a_new_edited_or_deleted_entry_invalidates_the_cache(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    entry = (await call(hass, "log", food="breakfast", kcal=300, color="yellow", when=local(2026, 11, 28, 8, 0).isoformat()))["entry"]  # type: ignore[index]
    freezer.move_to(DINNER)
    ai.queue(ideas(EGGS), ideas(STOCK), ideas(THIRD), ideas(EGGS))
    await status(hass)
    await call(hass, "log", food="apple", kcal=80, color="green", when=local(2026, 11, 28, 16, 0).isoformat())
    assert (await status(hass))["meal_ideas"][0]["title"] == "Skyr bowl"
    await call(hass, "update_entry", entry_id=entry["id"], kcal=400)
    assert (await status(hass))["meal_ideas"][0]["title"] == "Omelette"
    await call(hass, "delete_entry", entry_id=entry["id"])
    assert (await status(hass))["meal_ideas"][0]["title"] == "Eggs on bread"
    assert len(ai.tasks) == 4


async def test_lunch_and_dinner_have_their_own_cache(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(LUNCH)
    ai.queue(ideas(STOCK), ideas(EGGS))
    assert (await status(hass))["meal_ideas"][0]["meal"] == "lunch"
    freezer.move_to(DINNER)
    result = await status(hass)
    assert result["meal_ideas"][0]["meal"] == "dinner" and len(ai.tasks) == 2


# --- the prompt and the structured output -------------------------------------------------------------------------------------


async def test_the_prompt_has_plan_stock_and_what_is_left(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    await eaten(hass, 920)
    await call(hass, "log", food="porridge", kcal=350, color="yellow", when=local(2026, 11, 26, 8, 0).isoformat())
    await call(hass, "log", food="porridge", kcal=350, color="yellow", when=local(2026, 11, 27, 8, 0).isoformat())
    freezer.move_to(LUNCH)
    ai.queue(ideas(PLANNED))
    await status(hass)
    task = ai.tasks[0]
    text = task.instructions
    assert ai.fields(task) == {"idea1", "idea2", "idea3"} and task.name.endswith("suggest meal")
    assert "730 kcal to the bottom of the range" in text and "about 905 kcal to the middle of the range" in text and "1080 kcal to the top" in text
    assert "The meal is lunch" in text and "up to 2 ideas" in text and "Prefer the planned meal of today" in text
    assert "Linsencurry" in text and "450 kcal" in text and "22 g protein" in text and "50 g carbs" in text and "today" in text
    assert "Apfelkuchen" in text and "380 kcal" in text
    assert text.index("Linsencurry") < text.index("Apfelkuchen")
    assert "Grießnockerl" not in text  # discarded
    assert "Skyr: 500 g" in text and "Eier: 6 Stück (due 2026-12-01)" in text and "Feta" not in text  # Feta is expired
    assert "08:00 breakfast 920 kcal" in text and "porridge" in text.lower()
    for rule in ("own portion", "family", "modifications", "protein", "middle of the range", "colour", 'needs: '):
        assert rule in text, rule
    assert "shopping" in text  # takeout rules: see the takeout tests below


LEAN = ("lean", "skyr", "quark", "egg whites", "edamame", "chickpeas", "lentils", "chicken", "fish", "cottage cheese", "tofu", "15 g", "garnish", "full-fat cheese", "nuts", "seeds", "no lean source")


async def test_the_prompt_prefers_lean_protein(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(DINNER)  # the dinner prompt has the rule too
    ai.queue(ideas(EGGS))
    await status(hass)
    text = ai.tasks[0].instructions
    for word in LEAN:
        assert word in text, word


async def test_the_prompt_orders_modifications_and_wants_plain_titles(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(LUNCH)
    ai.queue(ideas(PLANNED))
    await status(hass)
    text = ai.tasks[0].instructions
    assert "by importance" in text and "one of the first two" in text
    assert "exactly the recipe title" in text and "no modifications in the title" in text


def idea_of(title: str, source: str) -> dict[str, Any]:
    return {"title": title, "source": source, "modifications": [], "kcal": 1, "protein_g": 1, "color": "green", "needs": ""}


@pytest.mark.parametrize(
    ("title", "source", "expected"),
    [
        ("Linsencurry, half portion", "planned", "Linsencurry"),
        ("linsencurry with extra protein", "week", "Linsencurry"),
        ("Apfelkuchen", "planned", "Apfelkuchen"),
        ("Apfelkuchn", "week", "Apfelkuchen"),                  # fuzzy
        ("Linsencurry with extra protein", "stock", "Linsencurry with extra protein"),
        ("Linsencurry, half", "takeout", "Linsencurry, half"),
        ("Something else", "planned", "Something else"),         # no candidate: left alone
    ],
)
def test_planned_and_week_titles_become_the_recipe_title(title: str, source: str, expected: str) -> None:
    assert mealideas.plain_titles([idea_of(title, source)], ["Linsencurry", "Apfelkuchen"], "Linsencurry")[0]["title"] == expected


@pytest.mark.parametrize(
    ("title", "source", "today", "expected"),
    [
        ("Linsencurry", "planned", "Linsencurry", "planned"),
        ("linsencurry", "planned", "Linsencurry", "planned"),
        ("Apfelkuchen", "planned", "Linsencurry", "week"),   # another candidate: a week recipe
        ("Something else", "planned", "Linsencurry", "week"),
        ("Linsencurry", "planned", "", "week"),              # no meal today
        ("Apfelkuchen", "week", "Linsencurry", "week"),
        ("Skyr bowl", "stock", "Linsencurry", "stock"),
        ("a Margherita", "takeout", "Linsencurry", "takeout"),
    ],
)
def test_only_todays_recipe_is_planned(title: str, source: str, today: str, expected: str) -> None:
    assert mealideas.plain_titles([idea_of(title, source)], ["Linsencurry", "Apfelkuchen"], today)[0]["source"] == expected


async def test_a_week_recipe_labelled_planned_is_spoken_as_this_weeks(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(LUNCH)
    ai.queue(ideas(PLANNED, "Apfelkuchen|planned|add 200 g skyr|500|40|green|"))
    result = await status(hass)
    assert [i["source"] for i in result["meal_ideas"]] == ["planned", "week"]
    service = await call(hass, "suggest_meal", meal="lunch")
    assert "Or this week's Apfelkuchen: add 200 grams skyr" in service["speech"]  # type: ignore[index]
    assert "planned Apfelkuchen" not in service["speech"]  # type: ignore[index]


async def test_a_title_with_modifications_is_spoken_as_the_recipe_title(
    hass: HomeAssistant, ai: FakeAI, home: Lists, preperoni: FakePreperoni, freezer: Any
) -> None:
    recipe = "Brussels Sprouts Pasta with Lemon Sauce"
    set_today(hass, recipe, recipe_id="r1", title=recipe, servings=4)
    freezer.move_to(LUNCH)
    ai.queue(ideas(
        f"{recipe}, half portion of pasta|planned|half the pasta; add 150 g edamame; add 80 g chickpeas|650|45|green|",
        "Apfelkuchen with extra protein|week|add 200 g skyr|500|40|green|",
    ))
    result = await status(hass)
    assert result["meal_ideas"][0]["title"] == recipe and result["meal_ideas"][1]["title"] == "Apfelkuchen"
    assert result["speech"].endswith(f"For lunch, the planned {recipe}: half the pasta and add 150 grams edamame, about 650 kilocalories.")
    service = await call(hass, "suggest_meal", meal="lunch")
    assert "half portion" not in service["speech"] and "Or this week's Apfelkuchen: add 200 grams skyr" in service["speech"]  # type: ignore[index]


# --- sizing ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("meal", "day_mid", "to_mid", "expected"),
    [
        ("lunch", 1825, 1825, (639, 543, 735)), ("dinner", 1825, 1825, (456, 388, 524)),
        ("dinner", 1825, 425, (425, 361, 489)),   # capped at what is left to the middle
        ("lunch", 600, 400, (250, 213, 288)),     # the floor; the band rounds half up
        ("lunch", 600, 200, (200, 170, 230)),     # no floor when less than 250 is left
        ("lunch", 1825, 0, (0, 0, 0)), ("dinner", 1825, -50, (0, 0, 0)),
    ],
)
def test_the_meal_target_is_a_share_of_the_day_capped_and_floored(meal: str, day_mid: int, to_mid: int, expected: tuple[int, int, int]) -> None:
    assert mealideas.meal_target(meal, day_mid, to_mid) == expected


async def test_the_lunch_prompt_sizes_one_meal_not_the_day(hass: HomeAssistant, ai: FakeAI, home: Lists) -> None:
    ai.queue(ideas(PLANNED))
    await call(hass, "suggest_meal", meal="lunch")  # nothing eaten: 1825 to the middle of the range
    text = ai.tasks[0].instructions
    assert "Size his portion for this one meal: about 639 kcal, between 543 and 735 kcal." in text
    assert "Never double the recipe servings to reach it; add protein instead." in text
    assert "Aim at the middle of the range for the whole idea" not in text
    assert "1825 kcal to the middle of the range" in text  # the range stays as context


async def test_the_dinner_target_is_capped_by_what_is_left(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    await eaten(hass, 1400)  # 425 to the middle
    freezer.move_to(DINNER)
    ai.queue(ideas(EGGS))
    await status(hass)
    assert "about 425 kcal, between 361 and 489 kcal." in ai.tasks[0].instructions


async def test_the_dinner_target_is_a_quarter_of_the_day(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(DINNER)
    ai.queue(ideas(EGGS))
    await call(hass, "suggest_meal", meal="dinner")  # nothing eaten: 0.25 x 1825
    assert "about 456 kcal, between 388 and 524 kcal." in ai.tasks[0].instructions


async def test_dinner_is_a_quick_meal_without_plan_lines(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(DINNER)
    ai.queue(ideas(EGGS))
    await call(hass, "suggest_meal", meal="dinner")
    text = ai.tasks[0].instructions
    assert "Planned meals" not in text and "Linsencurry" not in text and "Apfelkuchen" not in text
    assert "Prefer the planned meal" not in text
    assert "Skyr: 500 g" in text  # the stock is still there


QUICK = (
    "Dinner is a quick meal with no cooking: cold, or ready in 10 minutes with at most warming something up or "
    "cooking eggs. No pasta, rice, potatoes or other grains to boil, no oven. Each idea is a complete plate made "
    "from the stock list (for example wholegrain bread with quark and vegetables, skyr with fruit, scrambled eggs "
    "with salad, edamame). Modifications are the components with amounts."
)


async def test_the_dinner_prompt_is_about_a_quick_plate_not_the_family_recipe(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(DINNER)
    ai.queue(ideas(EGGS))
    await call(hass, "suggest_meal", meal="dinner")
    text = ai.tasks[0].instructions
    assert QUICK in text
    assert "family eats the normal recipe" not in text and "half the pasta or rice" not in text and "fewer carbs for him" not in text
    for kept in ("Size his portion for this one meal: about 456 kcal", "lean sources", "Include one takeout", "title|source|modifications|kcal|protein_g|color|needs", "by importance"):
        assert kept in text, kept


async def test_the_lunch_prompt_still_has_the_family_recipe_and_the_pasta_example(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(LUNCH)
    ai.queue(ideas(PLANNED))
    await call(hass, "suggest_meal", meal="lunch")
    text = ai.tasks[0].instructions
    assert "the family eats the normal recipe" in text and "half the pasta or rice" in text
    assert "Dinner is a quick meal" not in text and "no cooking" not in text


async def test_planned_and_week_ideas_are_dropped_for_dinner(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(DINNER)
    ai.queue(ideas(PLANNED, "Apfelkuchen|week|x|400|10|green|", EGGS), ideas(PLANNED))
    result = await call(hass, "suggest_meal", meal="dinner", count=3)
    assert [i["title"] for i in result["meal_ideas"]] == ["Eggs on bread"]  # type: ignore[index]
    freezer.tick(timedelta(minutes=31))
    with pytest.raises(HomeAssistantError):
        await call(hass, "suggest_meal", meal="dinner")


async def test_the_snack_meal_keeps_its_old_sizing(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to("2026-11-28 15:30:00+01:00")
    ai.queue(ideas(STOCK))
    await call(hass, "suggest_meal")
    text = ai.tasks[0].instructions
    assert "Aim at the middle of the range for the whole idea" in text and "Size his portion" not in text


async def test_an_idea_far_above_the_band_is_dropped_when_another_fits(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    ai.queue(ideas("Two servings|planned|2 servings instead of 1|1430|60|orange|", STOCK))
    result = await call(hass, "suggest_meal", meal="lunch")
    assert [i["title"] for i in result["meal_ideas"]] == ["Skyr bowl"]  # type: ignore[index]


def test_the_only_idea_is_kept_even_when_it_is_far_above_the_band() -> None:
    big = "Big|stock|x|1430|60|orange|"
    assert [i["kcal"] for i in mealideas.parse([big], limit=735)] == [1430]
    assert [i["kcal"] for i in mealideas.parse([big, "Big2|stock|x|1400|60|orange|"], limit=735)] == [1430, 1400]
    assert [i["kcal"] for i in mealideas.parse([big, "Small|stock|x|1100|60|orange|"], limit=735)] == [1100]  # 1.5 x 735 = 1102
    assert [i["kcal"] for i in mealideas.parse([big, big])] == [1430, 1430]  # no limit, no guard


async def test_cooked_meals_and_a_missing_plan_are_left_out(hass: HomeAssistant, ai: FakeAI, home: Lists, plan: FakePlan, freezer: Any) -> None:
    plan.response = {**PLAN, "data": {**PLAN["data"], "status": {"r2": "discarded", "r3": "cooked"}}}
    freezer.move_to(LUNCH)
    ai.queue(ideas(PLANNED), ideas(PLANNED))
    await status(hass)
    assert "Apfelkuchen" not in ai.tasks[0].instructions and "Linsencurry" in ai.tasks[0].instructions
    hass.states.async_remove("sensor.preperoni_week")
    hass.states.async_set("sensor.preperoni_today", "unavailable")
    freezer.tick(timedelta(minutes=31))
    await status(hass)
    assert "Linsencurry" not in ai.tasks[1].instructions and "Skyr: 500 g" in ai.tasks[1].instructions


async def test_a_recipe_without_cached_nutrition_is_still_listed_and_nothing_is_estimated(
    hass: HomeAssistant, ai: FakeAI, home: Lists, setup: Any, freezer: Any
) -> None:
    setup.runtime_data.manager.store._recipes.pop("r3")
    freezer.move_to(LUNCH)
    ai.queue(ideas(PLANNED))
    await status(hass)
    assert len(ai.tasks) == 1 and "Apfelkuchen" in ai.tasks[0].instructions


async def test_the_stock_list_is_capped_at_60_lines(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    home.items["todo.vorrat"] = [{"summary": f"Item{n:03d}", "description": "1", "status": "needs_action", "uid": str(n)} for n in range(80)]
    freezer.move_to(DINNER)
    ai.queue(ideas(EGGS))
    await status(hass)
    assert len([l for l in ai.tasks[0].instructions.splitlines() if l.startswith("- Item")]) == 60


async def test_the_ideas_are_parsed_from_the_packed_text(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(LUNCH)
    ai.queue(ideas(PLANNED, STOCK))
    result = await status(hass)
    assert result["meal_ideas"] == [
        {"meal": "lunch", "title": "Linsencurry", "source": "planned", "modifications": ["half the rice", "2 eggs on top"],
         "kcal": 650, "protein_g": 38, "color": "green", "needs": "",
         "recipe_id": "r1", "recipe_url": "https://preperoni-gamma.vercel.app/recipes/r1"},
        {"meal": "lunch", "title": "Skyr bowl", "source": "stock", "modifications": ["200 g skyr", "40 g oats"],
         "kcal": 450, "protein_g": 35, "color": "yellow", "needs": "berries"},
    ]


async def test_a_sloppy_packed_text_is_cleaned_and_a_broken_one_is_dropped(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(DINNER)
    ai.queue({"idea1": "no kcal here|planned|x|many|1|green|", "idea2": "  Soup | Canteen | add bread | 410 kcal | 20g | purple ", "idea3": ""})
    result = await status(hass)
    assert result["meal_ideas"] == [
        {"meal": "dinner", "title": "Soup", "source": "stock", "modifications": ["add bread"], "kcal": 410, "protein_g": 20, "color": "yellow", "needs": ""},
    ]


async def test_nothing_usable_is_a_failure_that_status_survives(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(DINNER)
    ai.queue({"idea1": "garbage"}, {"idea1": "garbage"})
    assert "meal_ideas" not in await status(hass)
    with pytest.raises(HomeAssistantError):
        await call(hass, "suggest_meal")


# --- the speech -------------------------------------------------------------------------------------------------------------


async def test_the_status_speech_appends_the_first_idea(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(LUNCH)
    ai.queue(ideas(PLANNED, STOCK))
    speech = (await status(hass))["speech"]
    assert speech.endswith("For lunch, the planned Linsencurry: half the rice and 2 eggs on top, about 650 kilocalories.")
    assert "Skyr" not in speech


async def test_the_service_speaks_at_most_two_ideas_one_sentence_each_in_spoken_units(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(LUNCH)
    ai.queue(ideas(PLANNED, STOCK, THIRD))
    result = await call(hass, "suggest_meal", count=3)
    assert len(result["meal_ideas"]) == 3
    assert result["speech"] == (
        "For lunch, the planned Linsencurry: half the rice and 2 eggs on top, about 650 kilocalories. "
        "Or Skyr bowl: 200 grams skyr and 40 grams oats, about 450 kilocalories, if you buy berries."
    )
    assert not SHORTHAND.search(result["speech"])


def test_the_speech_spells_out_every_unit() -> None:
    idea = {"title": "Rice 0.2% / beans", "source": "stock", "modifications": ["1 kg beans", "200 ml milk", "30 g nuts/seeds"], "kcal": 1, "needs": ""}
    text = mealideas.speech("lunch", [idea])
    assert text == "For lunch, Rice 0.2 percent beans: 1 kilogram beans and 200 millilitres milk, about 1 kilocalorie."
    assert not SHORTHAND.search(text)


def test_the_speech_is_short_two_modifications_no_parentheses_and_a_colon() -> None:
    idea = {
        "title": "Simple Semolina Dumpling Soup", "source": "planned", "kcal": 690, "needs": "",
        "modifications": [
            "use half the dumplings (about 50 percent less semolina)", "add 120 g Kichererbsen (drained, from stock)",
            "add 50 g Feta", "add 30 g Walnüsse on top", "sprinkle with chopped parsley",
        ],
    }
    expected = "For dinner, the planned Simple Semolina Dumpling Soup: use half the dumplings and add 120 grams Kichererbsen, about 690 kilocalories."
    assert mealideas.speech("dinner", [idea]) == expected
    assert len(idea["modifications"]) == 5  # the full list stays
    second = {**idea, "source": "week", "title": "Rote-Linsen-Tomaten-Suppe", "modifications": ["(only a note)", "one full serving (400 ml)"]}
    assert mealideas.speech("dinner", [idea, second, second]) == expected + " Or this week's Rote-Linsen-Tomaten-Suppe: one full serving, about 690 kilocalories."
    assert mealideas.speech("dinner", [{**idea, "modifications": ["(nothing else)"]}]) == "For dinner, the planned Simple Semolina Dumpling Soup, about 690 kilocalories."
    takeout = {**idea, "source": "takeout", "title": "a Margherita", "modifications": ["share the starter (ask first)", "no cola", "extra"]}
    assert mealideas.speech("dinner", [takeout]) == "For dinner: takeout, a Margherita, share the starter, no cola, about 690 kilocalories."


# --- snack priority -----------------------------------------------------------------------------------------------------------


async def test_the_evening_snack_wins_when_it_applies_and_both_are_never_appended(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    await eaten(hass, 920)
    freezer.move_to("2026-11-28 20:00:00+01:00")  # dinner window and snack window; the gap is 730
    ai.queue({"items": "250 g edamame", "total_kcal": 300, "total_protein_g": 20})
    result = await status(hass)
    assert len(ai.tasks) == 1 and ai.tasks[0].name.endswith("suggest snack")
    assert "snack_idea" in result and "meal_ideas" not in result
    assert "A snack idea" in result["speech"] and "For dinner" not in result["speech"]


async def test_the_dinner_idea_shows_up_once_the_snack_does_not_apply(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    await eaten(hass, 1500)  # the gap to the range is 150: no snack
    freezer.move_to("2026-11-28 20:00:00+01:00")
    ai.queue(ideas(EGGS))
    result = await status(hass)
    assert "snack_idea" not in result and "For dinner, Eggs on bread: 3 eggs and 2 slices of bread, about 420 kilocalories." in result["speech"]


async def test_a_failed_snack_call_leaves_room_for_the_meal_idea(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    await eaten(hass, 920)
    freezer.move_to("2026-11-28 20:00:00+01:00")
    ai.queue(HomeAssistantError("boom"), ideas(EGGS))
    result = await status(hass)
    assert "snack_idea" not in result and result["meal_ideas"][0]["title"] == "Eggs on bread"
    assert "A snack idea" not in result["speech"] and result["speech"].count("For dinner") == 1


# --- the service ---------------------------------------------------------------------------------------------------------------


async def test_the_service_picks_the_meal_by_time_and_forces_it(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    await eaten(hass, 300, hour=12)  # an entry in the window does not stop the service
    freezer.move_to(LUNCH)
    ai.queue(ideas(PLANNED, STOCK), ideas(STOCK), ideas(THIRD))
    auto = await call(hass, "suggest_meal")
    assert auto["meal"] == "lunch" and len(auto["meal_ideas"]) == 2 and "up to 2 ideas" in ai.tasks[0].instructions
    one = await call(hass, "suggest_meal", meal="dinner", count=1)
    assert one["meal"] == "dinner" and len(one["meal_ideas"]) == 1 and "up to 1 idea" in ai.tasks[1].instructions
    freezer.move_to("2026-11-28 15:30:00+01:00")
    snack = await call(hass, "suggest_meal")
    assert snack["meal"] == "snack" and snack["speech"].startswith("As a snack, ")


async def test_the_service_has_nothing_to_say_without_plan_and_stock(hass: HomeAssistant, ai: FakeAI, home: Lists) -> None:
    home.items["todo.vorrat"] = []
    hass.states.async_remove("sensor.preperoni_week")
    hass.states.async_set("sensor.preperoni_today", "unavailable")
    result = await call(hass, "suggest_meal")
    assert result["meal_ideas"] == [] and result["speech"] == "" and ai.tasks == []


@pytest.mark.parametrize("data", [{"count": 0}, {"count": 4}, {"meal": "brunch"}])
async def test_the_service_validates_its_fields(hass: HomeAssistant, ai: FakeAI, home: Lists, data: dict[str, Any]) -> None:
    with pytest.raises(Exception):  # noqa: B017
        await call(hass, "suggest_meal", **data)
    assert ai.tasks == []


async def test_a_slow_call_does_not_block_status_but_the_service_says_so(
    hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def slow(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        freezer.tick(timedelta(seconds=30))  # the test clock is frozen: let the time pass for the timeout
        await asyncio.sleep(30)
        return []

    monkeypatch.setattr("custom_components.food_intake.manager.MEAL_TIMEOUT", 0.05)
    monkeypatch.setattr("custom_components.food_intake.ai.AIClient.async_suggest_meal", slow)
    freezer.move_to(DINNER)
    result = await status(hass)
    assert "meal_ideas" not in result and "For dinner" not in result["speech"]
    assert "No meal ideas" in caplog.text
    with pytest.raises(HomeAssistantError):
        await call(hass, "suggest_meal")


# --- the context and the sensor --------------------------------------------------------------------------------------------------


async def test_the_context_has_the_cached_ideas(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(LUNCH)
    await hass.async_block_till_done()
    assert "Meal ideas" not in hass.states.get("sensor.food_intake_context").attributes["text"]
    ai.queue(ideas(PLANNED, STOCK))
    await status(hass)
    await hass.async_block_till_done()
    text = hass.states.get("sensor.food_intake_context").attributes["text"]
    assert "Meal ideas: lunch: Linsencurry (half the rice, 2 eggs on top), about 650 kcal; Skyr bowl (200 g skyr, 40 g oats), about 450 kcal (needs berries)." in text


async def test_the_todays_meal_sensor_gets_my_portion_from_the_cached_lunch_idea(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    entity = "sensor.food_intake_todays_meal"
    freezer.move_to(LUNCH)
    await hass.async_block_till_done()
    attrs = hass.states.get(entity).attributes  # type: ignore[union-attr]
    assert "my_portion" not in attrs and "my_portion_kcal" not in attrs
    ai.queue(ideas(STOCK, PLANNED))
    await status(hass)
    await hass.async_block_till_done()
    attrs = hass.states.get(entity).attributes  # type: ignore[union-attr]
    assert attrs["my_portion"] == "half the rice and 2 eggs on top" and attrs["my_portion_kcal"] == 650
    assert attrs["kcal_per_serving"] == 450


async def test_a_dinner_idea_or_a_lunch_without_the_planned_meal_gives_no_my_portion(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    entity = "sensor.food_intake_todays_meal"
    freezer.move_to(LUNCH)
    ai.queue(ideas(STOCK))
    await status(hass)
    freezer.move_to(DINNER)
    ai.queue(ideas(EGGS))
    await status(hass)
    await hass.async_block_till_done()
    assert "my_portion" not in hass.states.get(entity).attributes  # type: ignore[union-attr]


# --- takeout ------------------------------------------------------------------------------------------------------------------

TAKEOUT = "a Margherita|takeout|share the starter|700|28|yellow|"


async def test_a_saturday_dinner_may_include_one_takeout_idea(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(DINNER)
    ai.queue(ideas(EGGS, TAKEOUT))
    result = await call(hass, "suggest_meal")
    text = ai.tasks[0].instructions
    assert "source takeout" in text and "share the starter" in text and "Never suggest takeout" not in text
    assert [i["source"] for i in result["meal_ideas"]] == ["stock", "takeout"]  # type: ignore[index]
    assert result["speech"].endswith("Or takeout, a Margherita, share the starter, about 700 kilocalories.")  # type: ignore[index]


@pytest.mark.parametrize(
    ("moment", "include", "fallback"),
    [
        ("2026-11-27 18:00", True, False),   # Friday dinner
        ("2026-11-28 18:00", True, False),   # Saturday dinner
        ("2026-11-27 12:00", False, True),   # Friday lunch
        ("2026-11-24 18:00", False, True),   # Tuesday dinner
    ],
)
async def test_takeout_is_included_on_friday_and_saturday_dinner_and_otherwise_a_fallback(
    hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any, moment: str, include: bool, fallback: bool
) -> None:
    freezer.move_to(f"{moment}:00+01:00")
    ai.queue(ideas(EGGS))
    await call(hass, "suggest_meal", meal="dinner" if "18:00" in moment else "lunch")
    text = ai.tasks[0].instructions
    assert ("source takeout" in text and "Include one takeout" in text) is include
    assert ("only if neither the plan nor the stock" in text) is fallback
    assert "Never suggest takeout" not in text


async def test_without_takeouts_left_it_is_never_suggested(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    await call(hass, "log", food="pizza", kcal=900, color="orange", eating_out=True, when=local(2026, 11, 24, 19, 0).isoformat())
    freezer.move_to(DINNER)
    ai.queue(ideas(TAKEOUT, EGGS))
    result = await call(hass, "suggest_meal")
    assert "Never suggest takeout" in ai.tasks[0].instructions and "Include one takeout" not in ai.tasks[0].instructions
    assert [i["source"] for i in result["meal_ideas"]] == ["stock"]  # type: ignore[index]


async def test_a_takeout_only_answer_is_a_failure_when_none_is_left(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any, setup: Any) -> None:
    hass.config_entries.async_update_entry(setup, options={"eating_out_per_week": 0})
    await hass.async_block_till_done()
    freezer.move_to(DINNER)
    ai.queue(ideas(TAKEOUT))
    with pytest.raises(HomeAssistantError):
        await call(hass, "suggest_meal")


async def test_the_status_idea_can_be_a_takeout_on_saturday(hass: HomeAssistant, ai: FakeAI, home: Lists, freezer: Any) -> None:
    freezer.move_to(DINNER)
    ai.queue(ideas(TAKEOUT, EGGS))
    result = await status(hass)
    assert result["speech"].endswith("For dinner: takeout, a Margherita, share the starter, about 700 kilocalories.")
    assert result["eating_out_left"] == 1
