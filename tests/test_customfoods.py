"""Custom foods taught from a nutrition label: the catalog, the services, the endpoint, their use in logging."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import aiohttp
import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.food_intake import customfoods

from .conftest import FakeAI, call

pytestmark = pytest.mark.usefixtures("setup")

URL = "/api/food_intake/label"
ID = "media-source://media_source/local/food_intake"
PER_100 = {"kcal": 380, "protein_g": 12, "carbs_g": 60, "fat_g": 7}
LABEL_ANSWER = {
    "name": "Oat Flakes", "kcal": 380, "nutrients": "protein 12; carbs 60.5; fat 7; salt 0.01",
    "basis": "g", "serving": "40 g", "visual": "grey porridge in a white bowl",
}


async def save(hass: HomeAssistant, **kw: Any) -> dict[str, Any]:
    data: dict[str, Any] = {"name": "Oats", "per_100": dict(PER_100), "serving": {"amount": 40, "unit": "g"}}
    data.update(kw)
    if "components" in kw or kw.get("per_100", 1) is None:
        data.pop("serving", None)
    data = {k: v for k, v in data.items() if v is not None or k == "serving"}
    return (await call(hass, "save_food", **data))["food"]  # type: ignore[index]


async def listed(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    return {f["key"]: f for f in (await call(hass, "list_foods"))["foods"]}  # type: ignore[index]


@pytest.fixture
def photos(setup: object, media_dir: Path) -> Path:
    folder = media_dir / "food_intake"
    folder.mkdir()
    (folder / "before.jpg").write_bytes(b"\xff\xd8jpeg")
    return folder


# --- the pure helpers -----------------------------------------------------------------------------


def test_quantity_in_grams_or_millilitres_servings_and_containers() -> None:
    record = {"basis": "g", "per_100": {}, "serving": {"amount": 40, "unit": "g"}}
    assert customfoods.quantity(record, 200, "g", {}) == 200
    assert customfoods.quantity(record, 0.5, "kg", {}) == 500
    assert customfoods.quantity(record, 2, "servings", {}) == 80
    assert customfoods.quantity(record, 1, "pack", {}) == 40
    assert customfoods.quantity(record, 2, "glasses", {"glass": {"ml": 300}}) == 600
    assert customfoods.quantity(record, 1, "plate", {"plate": {"factor": 0.8}}) is None
    assert customfoods.quantity({"basis": "g", "per_100": {}, "serving": None}, 1, "serving", {}) is None
    assert customfoods.quantity(record, 1, "slice", {}) is None


# --- save, list, update, delete ---------------------------------------------------------------------


async def test_save_food_creates_a_record_with_all_fields(hass: HomeAssistant) -> None:
    food = await save(hass, aliases=["Haferflocken"], label_photo=f"{ID}/foods/l.jpg", ref_photos=[f"{ID}/foods/p.jpg"], visual_description="porridge")
    assert food["key"] == "oat"
    assert food["name"] == "Oats" and food["basis"] == "g"
    assert food["aliases"] == ["haferflocken", "oats"]
    assert food["per_100"] == {
        "kcal": 380, "protein_g": 12, "carbs_g": 60, "sugar_g": None, "fat_g": 7, "sat_fat_g": None, "fiber_g": None, "salt_g": None,
    }
    assert food["serving"] == {"amount": 40, "unit": "g"}
    assert (food["label_photo"], food["ref_photos"], food["visual_description"]) == (f"{ID}/foods/l.jpg", [f"{ID}/foods/p.jpg"], "porridge")
    assert food["created"] == food["updated"] == "2026-11-28T12:00:00+01:00"
    assert list(await listed(hass)) == ["oat"]


async def test_save_food_needs_a_name_and_kcal(hass: HomeAssistant) -> None:
    with pytest.raises(Exception):
        await call(hass, "save_food", name="Oats", per_100={"protein_g": 3})
    with pytest.raises(Exception):
        await call(hass, "save_food", per_100=dict(PER_100))
    assert await listed(hass) == {}


async def test_save_food_with_a_known_key_updates_and_keeps_what_it_is_not_given(hass: HomeAssistant, clock: Any) -> None:
    await save(hass, ref_photos=[f"{ID}/foods/p.jpg"], visual_description="porridge")
    clock.tick(timedelta(hours=1))
    food = await save(hass, key="oat", name="Rolled oats", per_100={"kcal": 370})
    assert food["name"] == "Rolled oats" and food["per_100"]["kcal"] == 370 and food["per_100"]["protein_g"] is None
    assert food["created"] == "2026-11-28T12:00:00+01:00" and food["updated"] == "2026-11-28T13:00:00+01:00"
    assert food["ref_photos"] == [f"{ID}/foods/p.jpg"] and food["visual_description"] == "porridge"
    assert "oats" in food["aliases"] and "rolled oats" in food["aliases"]
    assert list(await listed(hass)) == ["oat"]


async def test_update_food_changes_only_what_is_given(hass: HomeAssistant) -> None:
    await save(hass)
    food = (await call(hass, "update_food", key="oat", per_100={"protein_g": 13.5}, name="Porridge oats"))["food"]  # type: ignore[index]
    assert food["per_100"]["protein_g"] == 13.5 and food["per_100"]["kcal"] == 380
    assert food["name"] == "Porridge oats" and food["aliases"] == ["oats", "porridge oats"]
    cleared = (await call(hass, "update_food", key="oat", serving=None))["food"]  # type: ignore[index]
    assert cleared["serving"] is None
    set_ = (await call(hass, "update_food", key="oat", serving={"amount": 50, "unit": "g"}, aliases=["Haferflocken"]))["food"]  # type: ignore[index]
    assert set_["serving"] == {"amount": 50, "unit": "g"} and set_["aliases"] == ["haferflocken"]


async def test_update_and_delete_of_an_unknown_food_fail(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError):
        await call(hass, "update_food", key="nothing", name="x")
    with pytest.raises(ServiceValidationError):
        await call(hass, "delete_food", key="nothing")


async def test_delete_food_keeps_the_entries(hass: HomeAssistant) -> None:
    await save(hass)
    entry = (await call(hass, "log", food="oats", amount=100, unit="g"))["entry"]  # type: ignore[index]
    await call(hass, "delete_food", key="oat")
    assert await listed(hass) == {}
    kept = store_of_entry(hass)
    assert (kept["kcal"], kept["id"]) == (380, entry["id"])


def store_of_entry(hass: HomeAssistant) -> dict[str, Any]:
    entries = hass.config_entries.async_loaded_entries("food_intake")[0].runtime_data.manager.store.entries
    return entries[-1]


# --- logging with a custom food ---------------------------------------------------------------------


async def test_a_weight_is_computed_without_an_ai_call(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass)
    resp = await call(hass, "log", food="oats", amount=200, unit="g")
    entry = resp["entry"]  # type: ignore[index]
    assert ai.tasks == []
    assert (entry["kcal"], entry["protein_g"], entry["food_key"], entry["color"]) == (760, 24, "oat", "orange")
    assert (entry["carbs_g"], entry["fat_g"]) == (120, 14)  # exact label values need no macro estimate
    assert entry["confidence"] == "high" and entry["amount"] == 200 and entry["unit"] == "g"


async def test_the_alias_and_the_normalised_name_match(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass, aliases=["Haferflocken"])
    for food in ("Haferflocken", "Diced Oats", "oat"):
        entry = (await call(hass, "log", food=food, amount=100, unit="g"))["entry"]  # type: ignore[index]
        assert entry["kcal"] == 380 and entry["food_key"] == "oat", food
    assert ai.tasks == []


async def test_a_serving_uses_the_label_serving(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass)
    entry = (await call(hass, "log", food="oats", amount=1, unit="serving"))["entry"]  # type: ignore[index]
    assert (entry["kcal"], entry["protein_g"]) == (152, 4.8)
    assert ai.tasks == []
    entry = (await call(hass, "log", food="oats", amount=2, unit="portion"))["entry"]  # type: ignore[index]
    assert entry["kcal"] == 304


async def test_without_a_serving_the_ai_gives_the_grams_only(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass, serving=None)
    ai.queue({"grams": 50})
    entry = (await call(hass, "log", food="oats", amount=1, unit="serving"))["entry"]  # type: ignore[index]
    assert entry["kcal"] == 190
    assert len(ai.tasks) == 1 and ai.fields(ai.tasks[0]) == {"grams"} and ai.tasks[0].name.endswith("estimate amount")


async def test_a_container_of_known_size_needs_no_ai_and_an_unknown_one_asks_for_grams(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass, name="Oat drink", per_100={"kcal": 45, "protein_g": 1}, basis="ml", serving=None)
    await call(hass, "set_container", container="glass", ml=300)
    entry = (await call(hass, "log", food="oat drink", amount=2, unit="glass"))["entry"]  # type: ignore[index]
    assert (entry["kcal"], entry["water_ml"], entry["protein_g"]) == (270, 600, 6) and ai.tasks == []
    ai.queue({"grams": 200})
    entry = (await call(hass, "log", food="oat drink", amount=1, unit="plate"))["entry"]  # type: ignore[index]
    assert entry["kcal"] == 90 and len(ai.tasks) == 1


async def test_foods_without_a_custom_record_are_estimated_as_before(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass)
    ai.queue({"kcal": 120, "color": "green", "confidence": "high"})
    entry = (await call(hass, "log", food="apple", amount=1, unit="piece"))["entry"]  # type: ignore[index]
    assert entry["kcal"] == 120 and "protein_g" not in entry and len(ai.tasks) == 1


async def test_an_explicit_kcal_wins(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass)
    entry = (await call(hass, "log", food="oats", amount=100, unit="g", kcal=111, color="green"))["entry"]  # type: ignore[index]
    assert entry["kcal"] == 111 and "protein_g" not in entry


PHOTO = {"food": "oats", "food_key": "oat", "fraction_eaten": 1, "kcal_eaten": 999, "color": "yellow", "confidence": "high", "unit": "plate", "water_ml": 0}


@pytest.mark.usefixtures("photos")
async def test_a_photo_of_a_custom_food_uses_the_label_values(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass)
    ai.queue(dict(PHOTO), {"grams": 50})
    pending = (await call(hass, "log_photo", before=f"{ID}/before.jpg"))["pending"]  # type: ignore[index]
    assert (pending["kcal"], pending["protein_g"], pending["food_key"]) == (190, 6, "oat")
    assert [t.name.split(": ")[1] for t in ai.tasks] == ["analyse meal photo", "estimate amount"]
    assert len(ai.tasks[1].attachments) == 1  # the grams are read from the photo


@pytest.mark.usefixtures("photos")
async def test_a_photo_on_the_scale_uses_the_label_per_100(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass)
    ai.queue({**PHOTO, "scale": "food|250|10|200"})
    pending = (await call(hass, "log_photo", before=f"{ID}/before.jpg"))["pending"]  # type: ignore[index]
    assert (pending["amount"], pending["unit"], pending["kcal"], pending["protein_g"]) == (50, "g", 190, 6) and len(ai.tasks) == 1


@pytest.mark.usefixtures("photos")
async def test_a_photo_proposal_corrected_in_amount_scales_the_protein_too(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass)
    ai.queue(dict(PHOTO), {"grams": 50})
    await call(hass, "log_photo", before=f"{ID}/before.jpg")
    entry = (await call(hass, "confirm_pending", amount=0.5))["entry"]  # type: ignore[index]
    assert (entry["kcal"], entry["protein_g"]) == (95, 3)


@pytest.mark.usefixtures("photos")
async def test_saying_it_is_a_custom_food_uses_its_values(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass)
    ai.queue({**PHOTO, "food": "porridge", "food_key": "porridge", "unit": "bowl"})
    await call(hass, "log_photo", before=f"{ID}/before.jpg")
    ai.queue({"grams": 50})
    entry = (await call(hass, "confirm_pending", food="Oats"))["entry"]  # type: ignore[index]
    assert (entry["kcal"], entry["protein_g"], entry["food_key"]) == (190, 6, "oat")
    assert [t.name.split(": ")[1] for t in ai.tasks] == ["analyse meal photo", "estimate amount"]


# --- the context --------------------------------------------------------------------------------------


async def test_the_estimates_and_the_agent_text_list_the_custom_foods(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass)
    ai.queue({"kcal": 120, "color": "green", "confidence": "high"})
    await call(hass, "log", food="apple", amount=1, unit="piece")
    assert "Custom foods: Oats 380 kcal per 100 g, serving 40 g" in ai.tasks[-1].instructions
    await call(hass, "log", food="oats", amount=100, unit="g")
    text = str(hass.states.get("sensor.food_intake_context").attributes["text"])  # type: ignore[union-attr]
    assert "Custom foods: Oats 380 kcal per 100 g, serving 40 g" in text


# --- the label endpoint -----------------------------------------------------------------------------------


def form(**files: tuple[bytes, str] | str) -> aiohttp.FormData:
    data = aiohttp.FormData()
    for name, value in files.items():
        if isinstance(value, tuple):
            data.add_field(name, value[0], filename=f"{name}.jpg", content_type=value[1])
        else:
            data.add_field(name, value)
    return data


async def test_the_label_endpoint_needs_authentication(hass_client_no_auth) -> None:
    client = await hass_client_no_auth()
    assert (await client.post(URL, data=form(label=(b"\xff\xd8x", "image/jpeg")))).status == 401


async def test_a_label_gives_a_draft_and_stores_nothing(hass_client, hass: HomeAssistant, ai: FakeAI, media_dir: Path) -> None:
    ai.queue(dict(LABEL_ANSWER))
    client = await hass_client()
    resp = await client.post(URL, data=form(label=(b"\xff\xd8label", "image/jpeg"), prepared=(b"\xff\xd8food", "image/jpeg")))
    assert resp.status == 200
    draft = (await resp.json())["draft"]
    assert draft["name"] == "Oat Flakes" and draft["basis"] == "g"
    assert draft["per_100"] == {
        "kcal": 380, "protein_g": 12, "carbs_g": 60.5, "sugar_g": None, "fat_g": 7, "sat_fat_g": None, "fiber_g": None, "salt_g": 0.01,
    }
    assert draft["serving"] == {"amount": 40, "unit": "g"} and draft["visual_description"] == "grey porridge in a white bowl"
    files = sorted(p.relative_to(media_dir).as_posix() for p in (media_dir / "food_intake" / "foods").glob("*.jpg"))
    assert len(files) == 2 and all(f.startswith("food_intake/foods/") for f in files)
    assert draft["label_photo"] in {f"{ID}/foods/{Path(f).name}" for f in files}
    assert len(draft["ref_photos"]) == 1 and draft["ref_photos"][0] != draft["label_photo"]
    assert await listed(hass) == {}
    assert store_of_entry_count(hass) == 0


def store_of_entry_count(hass: HomeAssistant) -> int:
    return len(hass.config_entries.async_loaded_entries("food_intake")[0].runtime_data.manager.store.entries)


async def test_both_images_go_into_one_ai_call(hass_client, ai: FakeAI) -> None:
    ai.queue(dict(LABEL_ANSWER))
    client = await hass_client()
    body = await (await client.post(URL, data=form(label=(b"\xff\xd8label", "image/jpeg"), prepared=(b"\xff\xd8food", "image/jpeg")))).json()
    assert len(ai.tasks) == 1 and ai.tasks[0].name.endswith("read nutrition label")
    assert [a.media_content_id for a in ai.tasks[0].attachments] == [body["draft"]["label_photo"], body["draft"]["ref_photos"][0]]
    assert "kcal rather than kJ" in ai.tasks[0].instructions and "`visual`" in ai.tasks[0].instructions


async def test_a_label_alone_has_no_reference_photo(hass_client, ai: FakeAI) -> None:
    ai.queue({**LABEL_ANSWER, "visual": "", "serving": "", "name": ""})
    client = await hass_client()
    body = await (await client.post(URL, data=form(label=(b"\xff\xd8label", "image/jpeg")))).json()
    draft = body["draft"]
    assert (draft["ref_photos"], draft["visual_description"], draft["serving"], draft["name"]) == ([], None, None, "")
    assert len(ai.tasks[0].attachments) == 1 and "`visual`" in ai.tasks[0].instructions


async def test_a_label_without_kcal_is_an_error_and_a_ml_label_has_ml_basis(hass_client, ai: FakeAI) -> None:
    client = await hass_client()
    ai.queue({k: v for k, v in LABEL_ANSWER.items() if k != "kcal"})
    resp = await client.post(URL, data=form(label=(b"\xff\xd8x", "image/jpeg")))
    assert resp.status == 500 and "kcal" in (await resp.json())["error"]
    ai.queue({**LABEL_ANSWER, "basis": "ml", "serving": "250 ml"})
    draft = (await (await client.post(URL, data=form(label=(b"\xff\xd8x", "image/jpeg")))).json())["draft"]
    assert draft["basis"] == "ml" and draft["serving"] == {"amount": 250, "unit": "ml"}


async def test_the_label_field_is_required_and_must_be_an_image(hass_client, ai: FakeAI, media_dir: Path) -> None:
    client = await hass_client()
    assert (await client.post(URL, data=form(prepared=(b"\xff\xd8x", "image/jpeg")))).status == 400
    assert (await client.post(URL, data=form(label=(b"x", "text/plain")))).status == 400
    assert (await client.post(URL, data="not multipart")).status == 400
    assert ai.tasks == []


# --- the database source and composites -----------------------------------------------------------------

CODE = "4388844000001"
OFF_URL = f"https://world.openfoodfacts.org/api/v2/product/{CODE}"
MILK = {
    "product_name": "Skim Milk", "brands": "Acme", "quantity": "1 l", "product_quantity": "1000", "product_quantity_unit": "ml",
    "serving_size": "250 ml", "serving_quantity": "250", "categories_tags": ["en:beverages"],
    "nutriments": {
        "energy-kcal_100g": 35, "proteins_100g": 3.4, "carbohydrates_100g": 4.9, "sugars_100g": 4.9, "fat_100g": 0.1,
        "saturated-fat_100g": 0.1, "fiber_100g": 0, "salt_100g": 0.1,
    },
}
WHEY = {"kcal": 380, "protein_g": 80, "carbs_g": 6, "fat_g": 5}
SHAKE = [
    {"ref_type": "custom", "ref": "my whey powder", "name": "My whey powder", "amount": 30, "unit": "g"},
    {"ref_type": "off", "ref": CODE, "name": "Skim milk", "amount": 300, "unit": "ml"},
]


def milk(aioclient_mock: Any, **changes: Any) -> None:
    aioclient_mock.get(OFF_URL, json={"code": CODE, "status": 1, "product": {**MILK, **changes}})


async def shake(hass: HomeAssistant, aioclient_mock: Any, **kw: Any) -> dict[str, Any]:
    milk(aioclient_mock)
    await save(hass, name="My whey powder", per_100=dict(WHEY), serving=None)
    return await save(hass, name="Protein shake", components=SHAKE, per_100=None, **kw)


def test_off_products_have_all_values_per_100() -> None:
    from custom_components.food_intake.openfoodfacts import parse_product

    values = parse_product({"product": MILK})["per_100"]
    assert values == {
        "kcal": 35, "protein_g": 3.4, "carbs_g": 4.9, "sugar_g": 4.9, "fat_g": 0.1, "sat_fat_g": 0.1, "fiber_g": 0, "salt_g": 0.1,
    }


async def test_a_database_product_gives_a_draft_and_stores_nothing(hass: HomeAssistant, aioclient_mock) -> None:
    milk(aioclient_mock)
    draft = (await call(hass, "off_draft", code=CODE))["draft"]  # type: ignore[index]
    assert draft["name"] == "Acme Skim Milk" and draft["basis"] == "ml"
    assert draft["per_100"]["protein_g"] == 3.4 and draft["per_100"]["kcal"] == 35
    assert draft["serving"] == {"amount": 250, "unit": "ml"} and draft["source"] == {"type": "off", "code": CODE}
    assert (draft["label_photo"], draft["ref_photos"], draft["visual_description"]) == (None, [], None)
    assert await listed(hass) == {}


async def test_a_product_without_energy_or_unknown_gives_an_error(hass: HomeAssistant, aioclient_mock) -> None:
    milk(aioclient_mock, nutriments={})
    with pytest.raises(ServiceValidationError):
        await call(hass, "off_draft", code=CODE)


async def test_a_food_keeps_its_source(hass: HomeAssistant) -> None:
    assert (await save(hass))["source"] == {"type": "label"}
    food = await save(hass, name="Milk", source={"type": "off", "code": CODE})
    assert food["source"] == {"type": "off", "code": CODE}


async def test_a_composite_sums_its_components_and_caches_the_database_values(hass: HomeAssistant, aioclient_mock) -> None:
    food = await shake(hass, aioclient_mock)
    assert food["per_serving"] == {
        "kcal": 219, "protein_g": 34.2, "carbs_g": 16.5, "sugar_g": 14.7, "fat_g": 1.8, "sat_fat_g": 0.3, "fiber_g": 0, "salt_g": 0.3,
    }
    assert "per_100" not in food and food["source"] == {"type": "composite"}
    off = food["components"][1]
    assert off["per_100"]["protein_g"] == 3.4 and off["serving_g"] == 250 and off["ref"] == CODE
    assert food["components"][0]["ref"] == "my whey powder"


async def test_two_protein_shakes_are_exact_without_an_ai_call(hass: HomeAssistant, ai: FakeAI, aioclient_mock) -> None:
    await shake(hass, aioclient_mock)
    entry = (await call(hass, "log", food="protein shakes", amount=2, unit="portion"))["entry"]  # type: ignore[index]
    assert (entry["kcal"], entry["protein_g"], entry["food_key"]) == (438, 68.4, "protein shake")
    assert ai.tasks == []
    entry = (await call(hass, "log", food="a protein shake", amount=1, unit="piece"))["entry"]  # type: ignore[index]
    assert entry["kcal"] == 219 and ai.tasks == []


async def test_a_composite_with_a_total_can_be_logged_by_volume(hass: HomeAssistant, ai: FakeAI, aioclient_mock) -> None:
    food = await shake(hass, aioclient_mock, total={"amount": 330, "unit": "ml"})
    assert food["basis"] == "ml" and food["serving"] == {"amount": 330, "unit": "ml"}
    assert food["per_100"]["kcal"] == 66.4 and food["per_100"]["protein_g"] == 10.4
    entry = (await call(hass, "log", food="protein shake", amount=100, unit="ml"))["entry"]  # type: ignore[index]
    assert (entry["kcal"], entry["water_ml"]) == (66, 100) and ai.tasks == []
    entry = (await call(hass, "log", food="protein shake", amount=2, unit="serving"))["entry"]  # type: ignore[index]
    assert entry["kcal"] == 438 and ai.tasks == []


async def test_a_composite_without_a_total_asks_the_ai_for_the_serving_count_only(hass: HomeAssistant, ai: FakeAI, aioclient_mock) -> None:
    await shake(hass, aioclient_mock)
    ai.queue({"servings": 1.5})
    entry = (await call(hass, "log", food="protein shake", amount=400, unit="ml"))["entry"]  # type: ignore[index]
    assert entry["kcal"] == 328
    assert ai.fields(ai.tasks[0]) == {"servings"} and ai.tasks[0].name.endswith("estimate servings")


async def test_updating_a_component_recomputes_the_composite(hass: HomeAssistant, aioclient_mock) -> None:
    await shake(hass, aioclient_mock)
    await call(hass, "update_food", key="my whey powder", per_100={"kcal": 400})
    assert (await listed(hass))["protein shake"]["per_serving"]["kcal"] == 225
    await save(hass, key="my whey powder", name="My whey powder", per_100={"kcal": 420, "protein_g": 80})
    assert (await listed(hass))["protein shake"]["per_serving"]["kcal"] == 231


async def test_refreshing_fetches_the_database_values_again(hass: HomeAssistant, aioclient_mock) -> None:
    await shake(hass, aioclient_mock)
    aioclient_mock.clear_requests()
    milk(aioclient_mock, nutriments={**MILK["nutriments"], "energy-kcal_100g": 40})
    cached = await save(hass, name="Protein shake", components=SHAKE, per_100=None)
    assert cached["per_serving"]["kcal"] == 219 and aioclient_mock.call_count == 0
    fresh = await save(hass, name="Protein shake", components=SHAKE, per_100=None, refresh=True)
    assert fresh["per_serving"]["kcal"] == 234


async def test_a_used_component_cannot_be_deleted(hass: HomeAssistant, aioclient_mock) -> None:
    await shake(hass, aioclient_mock)
    with pytest.raises(ServiceValidationError, match="Protein shake"):
        await call(hass, "delete_food", key="my whey powder")
    await call(hass, "delete_food", key="protein shake")
    await call(hass, "delete_food", key="my whey powder")
    assert await listed(hass) == {}


async def test_a_composite_cannot_contain_itself_directly_or_indirectly(hass: HomeAssistant, aioclient_mock) -> None:
    await shake(hass, aioclient_mock)
    own = [{"ref_type": "custom", "ref": "protein shake", "name": "Protein shake", "amount": 1, "unit": "serving"}]
    with pytest.raises(ServiceValidationError, match="itself"):
        await save(hass, name="Protein shake", components=own, per_100=None)
    outer = [{"ref_type": "custom", "ref": "protein shake", "name": "Protein shake", "amount": 1, "unit": "serving"}]
    await save(hass, name="Gym bag", components=outer, per_100=None)
    loop = [{"ref_type": "custom", "ref": "gym bag", "name": "Gym bag", "amount": 1, "unit": "serving"}]
    with pytest.raises(ServiceValidationError, match="itself"):
        await save(hass, name="Protein shake", components=loop, per_100=None)
    assert (await listed(hass))["gym bag"]["per_serving"]["kcal"] == 219


async def test_bad_composites_are_refused(hass: HomeAssistant, aioclient_mock) -> None:
    await shake(hass, aioclient_mock)
    unknown = [{"ref_type": "custom", "ref": "nothing", "name": "x", "amount": 1, "unit": "g"}]
    with pytest.raises(ServiceValidationError):
        await save(hass, name="Bad", components=unknown, per_100=None)
    with pytest.raises(ServiceValidationError):
        await save(hass, name="Neither", per_100=None)
    with pytest.raises(ServiceValidationError):
        await call(hass, "update_food", key="protein shake", per_100={"kcal": 5})


async def test_the_context_shows_a_composite_per_serving(hass: HomeAssistant, ai: FakeAI, aioclient_mock) -> None:
    await shake(hass, aioclient_mock)
    ai.queue({"kcal": 120, "color": "green", "confidence": "high"})
    await call(hass, "log", food="apple", amount=1, unit="piece")
    assert "Protein shake 219 kcal per serving" in ai.tasks[-1].instructions


# --- recognising the prepared food from a photo --------------------------------------------------------------

LOOK = "grey porridge in a white bowl"


@pytest.mark.usefixtures("photos")
async def test_the_photo_instruction_lists_the_custom_foods(hass: HomeAssistant, ai: FakeAI) -> None:
    ai.queue({**PHOTO, "food_key": "apple"})
    await call(hass, "log_photo", before=f"{ID}/before.jpg")
    assert "Custom foods" not in ai.tasks[-1].instructions
    for n in range(17):
        await save(hass, name=f"Snack {n:02d}", visual_description=("x" * 300 if n == 0 else LOOK))
    ai.queue({**PHOTO, "food_key": "apple"})
    await call(hass, "log_photo", before=f"{ID}/before.jpg")
    text = ai.tasks[-1].instructions
    lines = [line for line in text.splitlines() if line.startswith("- snack ")]
    assert len(lines) == 15 and all(len(line) <= 120 for line in lines)
    assert "Custom foods" in text and "write food_key as its key, then |" in text
    assert any(LOOK in line for line in lines)
    assert ai.tasks[-1].instructions.count("`food_key`") == 1


@pytest.mark.usefixtures("photos")
async def test_a_matched_photo_is_linked_when_confirmed_and_says_so(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass)
    ai.queue({**PHOTO, "food_key": f"oat|{LOOK}"}, {"grams": 50})
    pending = (await call(hass, "log_photo", before=f"{ID}/before.jpg"))["pending"]  # type: ignore[index]
    assert pending["food_key"] == "oat" and pending["kcal"] == 190
    assert (await listed(hass))["oat"]["ref_photos"] == []  # nothing is linked before the yes
    resp = await call(hass, "confirm_pending")
    food = (await listed(hass))["oat"]
    assert food["ref_photos"] == [f"{ID}/before.jpg"] and food["visual_description"] == LOOK
    assert resp["speech"].endswith("Got it, I'll recognise Oats from now on.")  # type: ignore[index]
    assert "link_food" not in resp["entry"] and "visual" not in resp["entry"]  # type: ignore[index]


@pytest.mark.usefixtures("photos")
async def test_a_food_with_a_reference_photo_is_not_linked_again(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass, ref_photos=[f"{ID}/foods/p.jpg"], visual_description="porridge")
    ai.queue({**PHOTO, "food_key": f"oat|{LOOK}"}, {"grams": 50})
    await call(hass, "log_photo", before=f"{ID}/before.jpg")
    resp = await call(hass, "confirm_pending")
    food = (await listed(hass))["oat"]
    assert food["ref_photos"] == [f"{ID}/foods/p.jpg"] and food["visual_description"] == "porridge"
    assert "Got it" not in resp["speech"]  # type: ignore[index]


@pytest.mark.usefixtures("photos")
async def test_a_direct_log_links_at_once_and_keeps_a_written_look(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass, visual_description="mine")
    ai.queue({**PHOTO, "food_key": f"oat|{LOOK}"}, {"grams": 50})
    resp = await call(hass, "log_photo", before=f"{ID}/before.jpg", confirm=True)
    food = (await listed(hass))["oat"]
    assert food["ref_photos"] == [f"{ID}/before.jpg"] and food["visual_description"] == "mine"
    assert "Got it, I'll recognise Oats" in resp["speech"]  # type: ignore[index]


@pytest.mark.usefixtures("photos")
async def test_saying_it_is_my_food_links_the_photo_up_to_three_times(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass, ref_photos=["a", "b"])
    for expected in (3, 3):
        ai.queue({**PHOTO, "food": "porridge", "food_key": f"porridge|{LOOK}", "unit": "bowl"}, {"grams": 50})
        await call(hass, "log_photo", before=f"{ID}/before.jpg")
        resp = await call(hass, "confirm_pending", food="Oats")
        assert len((await listed(hass))["oat"]["ref_photos"]) == expected
    assert (await listed(hass))["oat"]["visual_description"] == LOOK
    assert "Got it" not in resp["speech"]  # type: ignore[index]  # the second photo was already linked


@pytest.mark.usefixtures("photos")
async def test_a_photo_without_a_look_still_parses(hass: HomeAssistant, ai: FakeAI) -> None:
    await save(hass)
    ai.queue({**PHOTO, "food_key": "oat"}, {"grams": 50})
    await call(hass, "log_photo", before=f"{ID}/before.jpg")
    await call(hass, "confirm_pending")
    food = (await listed(hass))["oat"]
    assert food["ref_photos"] == [f"{ID}/before.jpg"] and food["visual_description"] is None
