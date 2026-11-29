"""Tests for spoken units."""

from __future__ import annotations

import pytest

from custom_components.food_intake.feedback import spoken_unit


@pytest.mark.parametrize(
    ("amount", "unit", "spoken"),
    [
        (1, "kcal", "kilocalorie"), (2, "kcal", "kilocalories"), (0, "kcal", "kilocalories"),
        (1, "g", "gram"), (15, "g", "grams"), (1, "kg", "kilogram"), (70, "kg", "kilograms"),
        (1, "ml", "millilitre"), (250, "ml", "millilitres"), (1.0, "l", "litre"), (1.2, "l", "litres"),
        (1, "pcs", "piece"), (3, "pcs", "pieces"), (1, "pc", "piece"), (2, "pc", "pieces"),
        (2, "KG", "kilograms"), (2, " Ml ", "millilitres"),
        (2, "plate", "plate"), (1, "glass", "glass"), (3, "portion", "portion"), (2, "piece", "piece"),
        (1, "pack", "pack"), (2, "cup", "cup"), (2, "bowl", "bowl"), (2, "slice", "slice"),
    ],
)
def test_spoken_unit(amount: float, unit: str, spoken: str) -> None:
    assert spoken_unit(amount, unit) == spoken
