"""Tests for food_intake.log with an Open Food Facts barcode."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import probatio
import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.food_intake.openfoodfacts import density_color

from .conftest import FakeAI, call

pytestmark = pytest.mark.usefixtures("setup")

CODE = "7622210449283"
URL = f"https://world.openfoodfacts.org/api/v2/product/{CODE}"
VERSION = json.loads(
    (Path(__file__).parent.parent / "custom_components/food_intake/manifest.json").read_text()
)["version"]


def product(kcal: float | None = 450, **fields: Any) -> dict[str, Any]:
    """An OFF product response."""
    nutriments = {} if kcal is None else {"energy-kcal_100g": kcal}
    body = {"product_name": "Oat Bar", "brands": "Acme", "nutriments": nutriments}
    body.update(fields)
    return {"code": CODE, "status": 1, "product": body}


def found(aioclient_mock, **kwargs: Any) -> None:
    aioclient_mock.get(URL, json=product(**kwargs))


@pytest.mark.parametrize(
    ("kcal", "liquid", "color"),
    [
        (0, False, "green"), (99.9, False, "green"), (100, False, "yellow"), (240, False, "yellow"),
        (240.1, False, "orange"), (39.9, True, "green"), (40, True, "yellow"),
        (100, True, "yellow"), (100.1, True, "orange"),
    ],
)
def test_density_color(kcal: float, liquid: bool, color: str) -> None:
    assert density_color(kcal, liquid) == color


async def test_per_100g_with_grams(hass: HomeAssistant, ai: FakeAI, aioclient_mock) -> None:
    found(aioclient_mock)
    resp = await call(hass, "log", code=CODE, amount=40, unit="g", source="shortcut")

    entry = resp["entry"]
    assert (entry["food"], entry["kcal"], entry["color"], entry["confidence"]) == ("Acme Oat Bar", 180, "orange", "high")
    assert (entry["amount"], entry["unit"]) == (40.0, "g")
    assert (entry["source_db"], entry["barcode"], entry["source"]) == ("openfoodfacts", CODE, "shortcut")
    assert entry["note"] is None
    assert ai.tasks == []
    assert resp["speech"].startswith("Logged: Acme Oat Bar, 40 grams, 180 kilocalories (Open Food Facts). 1,720 kilocalories left today.")


async def test_given_food_color_and_kcal_win_over_the_product(hass: HomeAssistant, aioclient_mock) -> None:
    found(aioclient_mock)
    entry = (await call(hass, "log", code=CODE, food="my snack", color="green", amount=100, unit="g"))["entry"]
    assert (entry["food"], entry["color"], entry["kcal"]) == ("my snack", "green", 450)
    entry = (await call(hass, "log", code=CODE, kcal=100, amount=100, unit="g"))["entry"]
    assert entry["kcal"] == 100


async def test_name_without_brand(hass: HomeAssistant, aioclient_mock) -> None:
    found(aioclient_mock, brands="")
    assert (await call(hass, "log", code=CODE, amount=100, unit="g"))["entry"]["food"] == "Oat Bar"


@pytest.mark.parametrize("unit", ["portion", "serving", "piece"])
async def test_portion_uses_the_serving_quantity(hass: HomeAssistant, ai: FakeAI, aioclient_mock, unit: str) -> None:
    found(aioclient_mock, kcal=400, serving_quantity="30")
    entry = (await call(hass, "log", code=CODE, amount=2, unit=unit))["entry"]
    assert entry["kcal"] == 240
    assert entry["color"] == "orange"  # 400 kcal per 100 g, whatever the portion
    assert ai.tasks == []


async def test_portion_without_serving_quantity_asks_the_ai_for_grams(
    hass: HomeAssistant, ai: FakeAI, aioclient_mock
) -> None:
    found(aioclient_mock, kcal=400)
    ai.queue({"grams": 25})
    entry = (await call(hass, "log", code=CODE, amount=2))["entry"]

    assert entry["kcal"] == 200
    assert (entry["source_db"], entry["confidence"]) == ("openfoodfacts", "high")
    assert ai.fields(ai.tasks[0]) == {"grams"}
    assert "Acme Oat Bar" in ai.tasks[0].instructions


async def test_pack_uses_the_product_quantity(hass: HomeAssistant, aioclient_mock) -> None:
    found(aioclient_mock, kcal=100, product_quantity=500)
    entry = (await call(hass, "log", code=CODE, unit="pack"))["entry"]
    assert (entry["kcal"], entry["color"]) == (500, "yellow")


async def test_pack_without_quantity_falls_back_to_the_ai(hass: HomeAssistant, ai: FakeAI, aioclient_mock) -> None:
    found(aioclient_mock)
    ai.queue({"kcal": 300, "color": "yellow", "confidence": "low"})
    entry = (await call(hass, "log", code=CODE, unit="pack"))["entry"]
    assert entry["kcal"] == 300
    assert "Open Food Facts" in entry["note"]
    assert entry["source_db"] is None


async def test_kj_only_is_converted(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(
        URL, json={"status": 1, "product": {"product_name": "Tea Cake", "nutriments": {"energy_100g": 1046}}}
    )
    resp = await call(hass, "log", code=CODE, amount=100, unit="g")
    assert resp["entry"]["kcal"] == 250
    assert resp["entry"]["food"] == "Tea Cake"


@pytest.mark.parametrize(("kcal", "color", "expected"), [(39, "green", 98), (60, "yellow", 150), (120, "orange", 300)])
async def test_ml_uses_the_liquid_colour_scale(hass: HomeAssistant, aioclient_mock, kcal, color, expected) -> None:
    found(aioclient_mock, kcal=kcal)
    resp = await call(hass, "log", code=CODE, amount=250, unit="ml")
    assert (resp["entry"]["kcal"], resp["entry"]["color"]) == (expected, color)
    assert f"250 millilitres, {expected} kilocalories (Open Food Facts)" in resp["speech"]


async def test_a_pack_in_millilitres_counts_as_liquid(hass: HomeAssistant, aioclient_mock) -> None:
    found(aioclient_mock, kcal=50, product_quantity=1000, product_quantity_unit="ml")
    entry = (await call(hass, "log", code=CODE, unit="pack"))["entry"]
    assert (entry["kcal"], entry["color"]) == (500, "yellow")


async def test_the_same_energy_is_green_for_solids(hass: HomeAssistant, aioclient_mock) -> None:
    found(aioclient_mock, kcal=50, product_quantity=1000)
    assert (await call(hass, "log", code=CODE, unit="pack"))["entry"]["color"] == "green"


async def test_not_found_falls_back_to_the_ai_with_a_note(hass: HomeAssistant, ai: FakeAI, aioclient_mock) -> None:
    aioclient_mock.get(URL, status=404, json={"status": 0, "status_verbose": "product not found"})
    ai.queue({"kcal": 220, "color": "yellow", "confidence": "low"})
    resp = await call(hass, "log", code=CODE, food="oat bar", note="snack")

    entry = resp["entry"]
    assert (entry["kcal"], entry["confidence"], entry["barcode"], entry["source_db"]) == (220, "low", CODE, None)
    assert entry["note"] == "snack; Open Food Facts: not found"
    assert "(Open Food Facts)" not in resp["speech"]
    assert len(ai.tasks) == 1


async def test_status_zero_with_http_200_is_not_found(hass: HomeAssistant, ai: FakeAI, aioclient_mock) -> None:
    aioclient_mock.get(URL, json={"status": 0})
    ai.queue({"kcal": 220, "color": "yellow", "confidence": "low"})
    entry = (await call(hass, "log", code=CODE, food="oat bar"))["entry"]
    assert entry["note"] == "Open Food Facts: not found"


async def test_no_energy_falls_back_and_keeps_the_product_name(hass: HomeAssistant, ai: FakeAI, aioclient_mock) -> None:
    found(aioclient_mock, kcal=None)
    ai.queue({"kcal": 220, "color": "yellow", "confidence": "low"})
    entry = (await call(hass, "log", code=CODE, amount=100, unit="g"))["entry"]

    assert entry["food"] == "Acme Oat Bar"
    assert entry["note"] == "Open Food Facts: no energy values"
    assert "Acme Oat Bar" in ai.tasks[0].instructions


async def test_timeout_falls_back(hass: HomeAssistant, ai: FakeAI, aioclient_mock) -> None:
    aioclient_mock.get(URL, exc=TimeoutError())
    ai.queue({"kcal": 220, "color": "yellow", "confidence": "low"})
    entry = (await call(hass, "log", code=CODE, food="oat bar"))["entry"]
    assert entry["kcal"] == 220
    assert entry["note"] == "Open Food Facts: timeout"


async def test_http_error_falls_back(hass: HomeAssistant, ai: FakeAI, aioclient_mock) -> None:
    aioclient_mock.get(URL, status=503)
    ai.queue({"kcal": 220, "color": "yellow", "confidence": "low"})
    entry = (await call(hass, "log", code=CODE, food="oat bar"))["entry"]
    assert entry["note"] == "Open Food Facts: HTTP 503"


async def test_unreadable_answer_falls_back(hass: HomeAssistant, ai: FakeAI, aioclient_mock) -> None:
    aioclient_mock.get(URL, text="<html>oops</html>")
    ai.queue({"kcal": 220, "color": "yellow", "confidence": "low"})
    entry = (await call(hass, "log", code=CODE, food="oat bar"))["entry"]
    assert entry["kcal"] == 220
    assert entry["note"].startswith("Open Food Facts:")


async def test_failure_without_any_name_asks_for_a_food(hass: HomeAssistant, ai: FakeAI, aioclient_mock) -> None:
    aioclient_mock.get(URL, status=404, json={"status": 0})
    with pytest.raises(ServiceValidationError, match="Open Food Facts: not found"):
        await call(hass, "log", code=CODE)
    assert ai.tasks == []


async def test_cache_hit_makes_no_second_request(hass: HomeAssistant, aioclient_mock) -> None:
    found(aioclient_mock)
    first = (await call(hass, "log", code=CODE, amount=100, unit="g"))["entry"]
    second = (await call(hass, "log", code=CODE, amount=50, unit="g"))["entry"]

    assert aioclient_mock.call_count == 1
    assert (first["kcal"], second["kcal"]) == (450, 225)


async def test_failures_are_not_cached(hass: HomeAssistant, ai: FakeAI, aioclient_mock) -> None:
    aioclient_mock.get(URL, status=503)
    ai.queue({"kcal": 220, "color": "yellow", "confidence": "low"})
    await call(hass, "log", code=CODE, food="oat bar")
    aioclient_mock.clear_requests()
    found(aioclient_mock)
    entry = (await call(hass, "log", code=CODE, amount=100, unit="g"))["entry"]
    assert entry["kcal"] == 450


async def test_request_has_user_agent_and_fields(hass: HomeAssistant, aioclient_mock) -> None:
    found(aioclient_mock)
    await call(hass, "log", code=CODE, amount=100, unit="g")

    _, url, _, headers = aioclient_mock.mock_calls[0]
    assert headers["User-Agent"] == f"ha-food-intake/{VERSION} (https://github.com/marionebl/ha-food-intake)"
    fields = url.query["fields"].split(",")
    for field in ("product_name", "brands", "nutriments", "serving_quantity", "product_quantity"):
        assert field in fields


@pytest.mark.parametrize("barcode", ["1234567", "123456789012345", "12345abc", ""])
async def test_code_must_be_8_to_14_digits(hass: HomeAssistant, barcode: str) -> None:
    with pytest.raises(probatio.Invalid):
        await call(hass, "log", food="x", code=barcode, kcal=1, color="green")


@pytest.mark.parametrize("barcode", ["12345678", "12345678901234"])
async def test_valid_code_lengths(hass: HomeAssistant, aioclient_mock, barcode: str) -> None:
    aioclient_mock.get(f"https://world.openfoodfacts.org/api/v2/product/{barcode}", json=product())
    assert (await call(hass, "log", code=barcode, amount=100, unit="g"))["entry"]["barcode"] == barcode


async def test_food_or_code_is_required(hass: HomeAssistant) -> None:
    with pytest.raises(probatio.Invalid):
        await call(hass, "log", kcal=100, color="green")


async def test_barcode_speech_keeps_the_feedback_lines(hass: HomeAssistant, aioclient_mock) -> None:
    found(aioclient_mock, kcal=30)
    resp = await call(hass, "log", code=CODE, amount=100, unit="g")
    assert resp["entry"]["color"] == "green"
    assert resp["speech"].startswith("Logged: Acme Oat Bar, 100 grams, 30 kilocalories (Open Food Facts). 1,870 kilocalories left today.")
    assert resp["speech"].count("left today.") == 1


async def test_legacy_barcode_field_still_works(hass: HomeAssistant, aioclient_mock) -> None:
    found(aioclient_mock)
    resp = await call(hass, "log", barcode=CODE, amount=100, unit="g")
    assert (resp["entry"]["kcal"], resp["entry"]["source_db"]) == (450, "openfoodfacts")
    assert "(Open Food Facts)" in resp["speech"]


async def test_legacy_barcode_field_is_validated_too(hass: HomeAssistant) -> None:
    with pytest.raises(probatio.Invalid):
        await call(hass, "log", barcode="123", food="x", kcal=1, color="green")


async def test_code_and_barcode_together_use_the_code(hass: HomeAssistant, aioclient_mock) -> None:
    found(aioclient_mock)
    entry = (await call(hass, "log", code=CODE, barcode="12345678", amount=100, unit="g"))["entry"]
    assert entry["barcode"] == CODE
