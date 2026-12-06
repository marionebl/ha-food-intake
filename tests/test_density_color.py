import pytest

from custom_components.food_intake.openfoodfacts import density_color


@pytest.mark.parametrize(
    ("kcal_100", "liquid", "color"),
    [(54, True, "orange"), (45, True, "yellow"), (39, True, "green"), (54, False, "green")],
)
def test_drinks_use_stricter_bands(kcal_100, liquid, color) -> None:
    assert density_color(kcal_100, liquid) == color
