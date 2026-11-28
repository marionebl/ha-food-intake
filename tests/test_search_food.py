"""Tests for food_intake.search_food."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import probatio
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

from homeassistant.core import HomeAssistant

from .conftest import call

pytestmark = pytest.mark.usefixtures("setup")

URL = "https://search.openfoodfacts.org/search"
VERSION = json.loads(
    (Path(__file__).parent.parent / "custom_components/food_intake/manifest.json").read_text()
)["version"]
GERMANY = ' countries:"en:germany"'

BUENO = {
    "code": "4008400935225",
    "product_name": "Kinder Bueno",
    "brands": ["xx:kinder"],
    "quantity": "43g",
    "serving_quantity": 43.0,
    "nutriments": {"energy-kcal_100g": 553.49},
}


def serve(aioclient_mock, answer) -> list[str]:
    """Answer searches with answer(q) -> (status, body); returns the q values seen."""
    seen: list[str] = []

    async def side_effect(method, url, data):
        seen.append(url.query["q"])
        status, body = answer(url.query["q"])
        return AiohttpClientMockResponse(method, url, status=status, json=body)

    aioclient_mock.get(URL, side_effect=side_effect)
    return seen


def hits(*items: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    return 200, {"hits": list(items), "count": len(items)}


async def search(hass: HomeAssistant, query: str = "kinder bueno", **kwargs: Any) -> dict[str, Any]:
    result = await call(hass, "search_food", query=query, **kwargs)
    assert result is not None
    return result


async def test_search_uses_the_country_filter_and_returns_candidates(hass: HomeAssistant, aioclient_mock) -> None:
    seen = serve(aioclient_mock, lambda q: hits(BUENO))

    result = await search(hass)

    assert seen == ['kinder bueno' + GERMANY]
    assert result == {
        "candidates": [
            {
                "code": "4008400935225",
                "name": "Kinder Bueno",
                "brand": "Kinder",
                "quantity": "43g",
                "serving_g": 43.0,
                "kcal_100g": 553.5,
            }
        ]
    }


async def test_request_has_user_agent_page_size_and_fields(hass: HomeAssistant, aioclient_mock) -> None:
    serve(aioclient_mock, lambda q: hits(BUENO))
    await search(hass)

    _, url, _, headers = aioclient_mock.mock_calls[0]
    assert headers["User-Agent"] == f"ha-food-intake/{VERSION} (https://github.com/marionebl/ha-food-intake)"
    assert url.query["page_size"] == "6"
    for field in ("code", "product_name", "brands", "quantity", "serving_quantity", "nutriments"):
        assert field in url.query["fields"].split(",")


async def test_no_hits_with_the_filter_retries_once_without_it(hass: HomeAssistant, aioclient_mock) -> None:
    seen = serve(aioclient_mock, lambda q: hits() if "countries" in q else hits(BUENO))

    result = await search(hass)

    assert seen == ["kinder bueno" + GERMANY, "kinder bueno"]
    assert [c["code"] for c in result["candidates"]] == ["4008400935225"]


async def test_no_hits_at_all_returns_an_empty_list(hass: HomeAssistant, aioclient_mock) -> None:
    seen = serve(aioclient_mock, lambda q: hits())
    assert await search(hass) == {"candidates": []}
    assert len(seen) == 2


@pytest.mark.parametrize(
    ("brands", "brand"),
    [(["xx:kinder"], "Kinder"), (["fr:ferrero", "xx:x"], "Ferrero"), (["xx:hari bo"], "Hari Bo"),
     (["Alpro"], "Alpro"), ("xx:kinder,ferrero", "Kinder"), ([], ""), (None, "")],
)
async def test_brand_loses_its_language_prefix(hass: HomeAssistant, aioclient_mock, brands, brand) -> None:
    serve(aioclient_mock, lambda q: hits({**BUENO, "brands": brands}))
    assert (await search(hass))["candidates"][0]["brand"] == brand


async def test_missing_energy_is_null_and_kj_is_converted(hass: HomeAssistant, aioclient_mock) -> None:
    serve(
        aioclient_mock,
        lambda q: hits(
            {**BUENO, "nutriments": {}},
            {**BUENO, "code": "2", "nutriments": {"energy_100g": 1046}},
            {"code": "3", "product_name": "No serving"},
        ),
    )
    first, second, third = (await search(hass))["candidates"]
    assert first["kcal_100g"] is None
    assert second["kcal_100g"] == 250.0
    assert (third["kcal_100g"], third["serving_g"], third["quantity"], third["brand"]) == (None, None, "", "")


async def test_hits_without_a_code_are_skipped(hass: HomeAssistant, aioclient_mock) -> None:
    serve(aioclient_mock, lambda q: hits({"product_name": "ghost"}, BUENO))
    assert [c["code"] for c in (await search(hass))["candidates"]] == ["4008400935225"]


async def test_http_400_returns_the_error_and_does_not_raise(hass: HomeAssistant, aioclient_mock) -> None:
    serve(aioclient_mock, lambda q: (400, {"errors": [{"title": "QueryCheckError"}]}))
    assert await search(hass) == {"candidates": [], "error": "Open Food Facts: HTTP 400"}


async def test_errors_in_a_200_answer_are_reported(hass: HomeAssistant, aioclient_mock) -> None:
    serve(aioclient_mock, lambda q: (200, {"hits": [], "errors": [{"title": "QueryCheckError"}]}))
    result = await search(hass)
    assert result["candidates"] == []
    assert result["error"].startswith("Open Food Facts:")


async def test_timeout_returns_the_error(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(URL, exc=TimeoutError())
    assert await search(hass) == {"candidates": [], "error": "Open Food Facts: timeout"}


async def test_unreadable_answer_returns_the_error(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(URL, text="<html>oops</html>")
    result = await search(hass)
    assert result["candidates"] == [] and result["error"].startswith("Open Food Facts:")


async def test_same_query_is_served_from_the_cache(hass: HomeAssistant, aioclient_mock) -> None:
    serve(aioclient_mock, lambda q: hits(BUENO))
    first = await search(hass)
    second = await search(hass, "  Kinder   BUENO ")
    assert aioclient_mock.call_count == 1
    assert first == second
    await search(hass, "nutella")
    assert aioclient_mock.call_count == 2


async def test_cache_expires_after_an_hour(hass: HomeAssistant, aioclient_mock) -> None:
    serve(aioclient_mock, lambda q: hits(BUENO))
    with patch("custom_components.food_intake.manager.monotonic") as clock:
        clock.return_value = 1000.0
        await search(hass)
        clock.return_value = 1000.0 + 3599
        await search(hass)
        assert aioclient_mock.call_count == 1
        clock.return_value = 1000.0 + 3601
        await search(hass)
    assert aioclient_mock.call_count == 2


async def test_errors_are_not_cached(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(URL, status=503)
    assert "error" in await search(hass)
    aioclient_mock.clear_requests()
    serve(aioclient_mock, lambda q: hits(BUENO))
    assert (await search(hass))["candidates"][0]["code"] == "4008400935225"


@pytest.mark.parametrize(("limit", "page_size"), [(3, "3"), (10, "10"), (50, "10")])
async def test_limit_is_passed_on_and_capped_at_10(hass: HomeAssistant, aioclient_mock, limit, page_size) -> None:
    many = [{**BUENO, "code": f"{40084009352 + n}"} for n in range(12)]
    serve(aioclient_mock, lambda q: hits(*many))

    result = await search(hass, limit=limit)

    assert aioclient_mock.mock_calls[0][1].query["page_size"] == page_size
    assert len(result["candidates"]) == int(page_size)


@pytest.mark.parametrize("data", [{}, {"query": ""}, {"query": "x", "limit": 0}])
async def test_query_is_required_and_limit_positive(hass: HomeAssistant, data: dict) -> None:
    with pytest.raises(probatio.Invalid):
        await call(hass, "search_food", **data)
