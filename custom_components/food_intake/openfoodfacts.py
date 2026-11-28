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
FIELDS = (
    "product_name,brands,nutriments,serving_size,serving_quantity,"
    "product_quantity,product_quantity_unit,quantity"
)
TIMEOUT_SECONDS = 10
KJ_PER_KCAL = 4.184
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
    serving = _number(product.get("serving_quantity"))
    pack = _number(product.get("product_quantity"))
    sizes = f"{_text(product.get('quantity'))} {_text(product.get('serving_size'))}"
    return {
        "name": f"{brand} {_text(product.get('product_name'))}".strip(),
        "kcal_100g": kcal,
        "serving_g": serving if serving and serving > 0 else None,
        "pack": pack if pack and pack > 0 else None,
        "liquid": _text(product.get("product_quantity_unit")).lower() in ("ml", "cl", "l")
        or bool(_VOLUME.search(sizes)),
    }


async def async_fetch(hass: HomeAssistant, barcode: str) -> dict[str, Any]:
    """Fetch and parse a product; raises OffError."""
    version = (await async_get_integration(hass, DOMAIN)).version
    headers = {
        "User-Agent": f"ha-food-intake/{version} (https://github.com/marionebl/ha-food-intake)"
    }
    try:
        async with async_get_clientsession(hass).get(
            API.format(barcode=barcode),
            params={"fields": FIELDS},
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS),
        ) as resp:
            if resp.status == 404:
                raise OffError("not found")
            if resp.status != 200:
                raise OffError(f"HTTP {resp.status}")
            body = await resp.json(content_type=None)
    except TimeoutError as err:
        raise OffError("timeout") from err
    except (aiohttp.ClientError, ValueError) as err:
        raise OffError(str(err) or type(err).__name__) from err
    return parse_product(body)
