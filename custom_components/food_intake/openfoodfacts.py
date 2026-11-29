"""Open Food Facts product lookup by barcode."""

from __future__ import annotations

import re
from typing import Any

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.loader import async_get_integration

from .const import DOMAIN

SOURCE_DB = "openfoodfacts"
API = "https://world.openfoodfacts.org/api/v2/product/{barcode}"
SEARCH_API = "https://search.openfoodfacts.org/search"
SEARCH_FIELDS = "code,product_name,brands,quantity,serving_quantity,nutriments"
GERMANY = ' countries:"en:germany"'
FIELDS = (
    "product_name,brands,nutriments,serving_size,serving_quantity,"
    "product_quantity,product_quantity_unit,quantity,categories_tags"
)
TIMEOUT_SECONDS = 10
KJ_PER_KCAL = 4.184
PER_100_FIELDS = {
    "protein_g": "proteins_100g", "carbs_g": "carbohydrates_100g", "sugar_g": "sugars_100g",
    "fat_g": "fat_100g", "sat_fat_g": "saturated-fat_100g", "fiber_g": "fiber_100g", "salt_g": "salt_100g",
}
_VOLUME = re.compile(r"\d\s*(ml|cl|l)\b", re.IGNORECASE)


class OffError(Exception):
    """Open Food Facts could not give a product; str() is a short reason."""


def density_color(kcal_100g: float, liquid: bool) -> str:
    """Noom-style colour from energy density per 100 g or 100 ml."""
    green, orange = (40, 100) if liquid else (100, 240)
    if kcal_100g < green:
        return "green"
    return "yellow" if kcal_100g <= orange else "orange"


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def parse_product(body: Any) -> dict[str, Any]:
    """Reduce an API answer to the values we use; kcal_100g is None if missing."""
    product = body.get("product") if isinstance(body, dict) else None
    if not isinstance(product, dict) or body.get("status") == 0:
        raise OffError("not found")
    nutriments = product.get("nutriments")
    nutriments = nutriments if isinstance(nutriments, dict) else {}
    kcal = _number(nutriments.get("energy-kcal_100g"))
    if kcal is None and (kj := _number(nutriments.get("energy_100g"))) is not None:
        kcal = kj / KJ_PER_KCAL
    brand = _text(product.get("brands")).split(",")[0].strip()
    values = {key: _number(nutriments.get(field)) for key, field in PER_100_FIELDS.items()}
    values["kcal"] = None if kcal is None else round(kcal, 1)
    serving = _number(product.get("serving_quantity"))
    pack = _number(product.get("product_quantity"))
    sizes = f"{_text(product.get('quantity'))} {_text(product.get('serving_size'))}"
    tags = product.get("categories_tags")
    return {
        "beverage": isinstance(tags, list) and "en:beverages" in tags,
        "name": f"{brand} {_text(product.get('product_name'))}".strip(),
        "kcal_100g": kcal,
        "per_100": values,
        "serving_g": serving if serving and serving > 0 else None,
        "pack": pack if pack and pack > 0 else None,
        "liquid": _text(product.get("product_quantity_unit")).lower() in ("ml", "cl", "l")
        or bool(_VOLUME.search(sizes)),
    }


async def _get(hass: HomeAssistant, url: str, params: dict[str, str]) -> Any:
    """GET JSON from Open Food Facts; raises OffError."""
    version = (await async_get_integration(hass, DOMAIN)).version
    headers = {
        "User-Agent": f"ha-food-intake/{version} (https://github.com/marionebl/ha-food-intake)"
    }
    try:
        async with async_get_clientsession(hass).get(
            url,
            params=params,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS),
        ) as resp:
            if resp.status == 404:
                raise OffError("not found")
            if resp.status != 200:
                raise OffError(f"HTTP {resp.status}")
            return await resp.json(content_type=None)
    except TimeoutError as err:
        raise OffError("timeout") from err
    except (aiohttp.ClientError, ValueError) as err:
        raise OffError(str(err) or type(err).__name__) from err


async def async_fetch(hass: HomeAssistant, barcode: str) -> dict[str, Any]:
    """Fetch and parse a product; raises OffError."""
    body = await _get(hass, API.format(barcode=barcode), {"fields": FIELDS})
    return parse_product(body)


def _brand(value: Any) -> str:
    """First brand without its "xx:" language prefix, words capitalised."""
    first = value[0] if isinstance(value, list) and value else value
    brand = re.sub(r"^[a-z]{2,3}:", "", _text(first).split(",")[0].strip())
    return " ".join(word[:1].upper() + word[1:] for word in brand.split())


def parse_candidate(hit: Any) -> dict[str, Any] | None:
    """One search hit as a candidate; None without a code."""
    if not isinstance(hit, dict) or not hit.get("code"):
        return None
    nutriments = hit.get("nutriments")
    nutriments = nutriments if isinstance(nutriments, dict) else {}
    kcal = _number(nutriments.get("energy-kcal_100g"))
    if kcal is None and (kj := _number(nutriments.get("energy_100g"))) is not None:
        kcal = kj / KJ_PER_KCAL
    serving = _number(hit.get("serving_quantity"))
    return {
        "code": str(hit["code"]),
        "name": _text(hit.get("product_name")),
        "brand": _brand(hit.get("brands")),
        "quantity": _text(hit.get("quantity")),
        "serving_g": serving if serving and serving > 0 else None,
        "kcal_100g": round(kcal, 1) if kcal is not None else None,
    }


async def _search_once(hass: HomeAssistant, query: str, limit: int) -> list[dict[str, Any]]:
    body = await _get(
        hass,
        SEARCH_API,
        {"q": query, "page_size": str(limit), "fields": SEARCH_FIELDS},
    )
    if not isinstance(body, dict) or body.get("errors"):
        raise OffError("search failed")
    hits = body.get("hits")
    candidates = (parse_candidate(hit) for hit in hits) if isinstance(hits, list) else ()
    return [c for c in candidates if c][:limit]


async def async_search(hass: HomeAssistant, query: str, limit: int) -> list[dict[str, Any]]:
    """Search by text, Germany first; retry once without the country filter if empty."""
    return await _search_once(hass, query + GERMANY, limit) or await _search_once(
        hass, query, limit
    )
