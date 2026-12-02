"""Sensors for Food Intake."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfMass, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN, RANGE_POSITIONS
from .macros import KCAL_PER_G, KEYS, TARGETS
from .coordinator import FoodIntakeConfigEntry, FoodIntakeCoordinator

KCAL = "kcal"


@dataclass(frozen=True, kw_only=True)
class FoodIntakeSensorDescription(SensorEntityDescription):
    """Sensor description with a value getter on the coordinator snapshot."""

    value_fn: Callable[[dict[str, Any]], Any]
    attrs_fn: Callable[[dict[str, Any]], Mapping[str, Any]] | None = None
    resets_daily: bool = False


def _entry_summary(entry: dict[str, Any]) -> dict[str, Any]:
    ts = dt_util.parse_datetime(entry["ts"])
    return {
        "id": entry["id"],
        "time": dt_util.as_local(ts).strftime("%H:%M"),
        "food": entry["food"],
        "kcal": entry["kcal"],
        "color": entry["color"],
    }


def _daily(key: str, color: str | None = None) -> FoodIntakeSensorDescription:
    return FoodIntakeSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=KCAL,
        state_class=SensorStateClass.TOTAL,
        resets_daily=True,
        value_fn=(
            (lambda d: d["status"]["eaten"])
            if color is None
            else (lambda d: d["status"]["colors"][color])
        ),
        attrs_fn=(
            (lambda d: {"entries": [_entry_summary(e) for e in d["status"]["entries"]]})
            if color is None
            else None
        ),
    )


def _macro_sensors() -> tuple[FoodIntakeSensorDescription, ...]:
    """Grams and energy share of protein, carbs and fat today, with the target range."""
    result: list[FoodIntakeSensorDescription] = []
    for key in KEYS:
        name = key.removesuffix("_g")
        low, high = TARGETS[key]

        def grams(d: dict[str, Any], key: str = key) -> float:
            return d["status"]["macros"]["grams"][key]

        def share(d: dict[str, Any], key: str = key) -> int:
            return d["status"]["macros"]["share_pct"][key]

        def attrs(d: dict[str, Any], key: str = key, low: int = low, high: int = high) -> dict[str, Any]:
            m, budget = d["status"]["macros"], d["status"]["budget"]
            return {
                "share_pct": m["share_pct"][key], "target_low_pct": low, "target_high_pct": high,
                "target_low_g": round(budget * low / 100 / KCAL_PER_G[key]),
                "target_high_g": round(budget * high / 100 / KCAL_PER_G[key]),
                "position": m["position"][key], "entries_missing": m["entries_missing"],
            }

        result += [
            FoodIntakeSensorDescription(
                key=f"{name}_today", translation_key=f"{name}_today", native_unit_of_measurement="g",
                state_class=SensorStateClass.TOTAL, resets_daily=True, value_fn=grams, attrs_fn=attrs,
            ),
            FoodIntakeSensorDescription(
                key=f"{name}_share", translation_key=f"{name}_share", native_unit_of_measurement="%",
                state_class=SensorStateClass.MEASUREMENT, value_fn=share,
            ),
        ]
    return tuple(result)


SENSORS = (
    _daily("eaten_today"),
    FoodIntakeSensorDescription(
        key="budget", translation_key="budget", native_unit_of_measurement=KCAL,
        state_class=SensorStateClass.MEASUREMENT, value_fn=lambda d: d["status"]["budget"],
    ),
    FoodIntakeSensorDescription(
        key="base_budget", translation_key="base_budget", native_unit_of_measurement=KCAL,
        state_class=SensorStateClass.MEASUREMENT, value_fn=lambda d: d["status"]["base_budget"],
    ),
    FoodIntakeSensorDescription(
        key="activity_bonus", translation_key="activity_bonus", native_unit_of_measurement=KCAL,
        state_class=SensorStateClass.MEASUREMENT, value_fn=lambda d: d["status"]["activity_bonus"],
    ),
    FoodIntakeSensorDescription(
        key="remaining", translation_key="remaining", native_unit_of_measurement=KCAL,
        state_class=SensorStateClass.MEASUREMENT, value_fn=lambda d: d["status"]["remaining"],
    ),
    FoodIntakeSensorDescription(
        key="range_low", translation_key="range_low", native_unit_of_measurement=KCAL,
        state_class=SensorStateClass.MEASUREMENT, value_fn=lambda d: d["status"]["range_low"],
    ),
    FoodIntakeSensorDescription(
        key="range_high", translation_key="range_high", native_unit_of_measurement=KCAL,
        state_class=SensorStateClass.MEASUREMENT, value_fn=lambda d: d["status"]["range_high"],
    ),
    FoodIntakeSensorDescription(
        key="range_position", translation_key="range_position",
        device_class=SensorDeviceClass.ENUM, options=list(RANGE_POSITIONS),
        value_fn=lambda d: d["status"]["range_position"],
    ),
    FoodIntakeSensorDescription(
        key="range_deviation", translation_key="range_deviation", native_unit_of_measurement=KCAL,
        state_class=SensorStateClass.MEASUREMENT, value_fn=lambda d: d["status"]["range_deviation"],
    ),
    FoodIntakeSensorDescription(
        key="water_today", translation_key="water_today",
        device_class=SensorDeviceClass.VOLUME, native_unit_of_measurement=UnitOfVolume.MILLILITERS,
        state_class=SensorStateClass.TOTAL, resets_daily=True,
        value_fn=lambda d: d["status"]["water_ml"],
    ),
    FoodIntakeSensorDescription(
        key="context", translation_key="context",
        value_fn=lambda d: d["pending_count"],
        attrs_fn=lambda d: {"text": d["context"]},
    ),
    FoodIntakeSensorDescription(
        key="todays_meal", translation_key="todays_meal",
        value_fn=lambda d: d["todays_meal"]["title"] if d["todays_meal"] else "none",
        attrs_fn=lambda d: {k: v for k, v in d["todays_meal"].items() if k != "title"} if d["todays_meal"] else {},
    ),
    *_macro_sensors(),
    _daily("green_today", "green"),
    _daily("yellow_today", "yellow"),
    _daily("orange_today", "orange"),
    FoodIntakeSensorDescription(
        key="tdee", translation_key="tdee", native_unit_of_measurement=KCAL,
        state_class=SensorStateClass.MEASUREMENT, value_fn=lambda d: d["status"]["tdee"],
        attrs_fn=lambda d: {"source": d["status"]["tdee_source"], "days_used": d["tdee_days_used"]},
    ),
    FoodIntakeSensorDescription(
        key="trend_weight", translation_key="trend_weight",
        device_class=SensorDeviceClass.WEIGHT, native_unit_of_measurement=UnitOfMass.KILOGRAMS,
        state_class=SensorStateClass.MEASUREMENT, value_fn=lambda d: d["status"]["trend_weight"],
    ),
    FoodIntakeSensorDescription(
        key="to_target", translation_key="to_target",
        device_class=SensorDeviceClass.WEIGHT, native_unit_of_measurement=UnitOfMass.KILOGRAMS,
        state_class=SensorStateClass.MEASUREMENT, value_fn=lambda d: d["status"]["to_target"],
    ),
    FoodIntakeSensorDescription(
        key="target_date", translation_key="target_date", device_class=SensorDeviceClass.DATE,
        value_fn=lambda d: (
            date.fromisoformat(d["status"]["target_date"]) if d["status"]["target_date"] else None
        ),
    ),
    FoodIntakeSensorDescription(
        key="intake_7d_avg", translation_key="intake_7d_avg", native_unit_of_measurement=KCAL,
        state_class=SensorStateClass.MEASUREMENT, value_fn=lambda d: d["intake_7d_avg"],
    ),
    FoodIntakeSensorDescription(
        key="last_entry", translation_key="last_entry",
        value_fn=lambda d: d["last_entry"]["food"] if d["last_entry"] else None,
        attrs_fn=lambda d: {"entry": d["last_entry"]} if d["last_entry"] else {},
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FoodIntakeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    coordinator = entry.runtime_data
    async_add_entities(FoodIntakeSensor(coordinator, d) for d in SENSORS)


class FoodIntakeSensor(CoordinatorEntity[FoodIntakeCoordinator], SensorEntity):
    """One value of the day's snapshot."""

    _attr_has_entity_name = True
    # The context text changes with every log and would only fill the database.
    _unrecorded_attributes = frozenset({"text"})
    entity_description: FoodIntakeSensorDescription

    def __init__(self, coordinator: FoodIntakeCoordinator, description: FoodIntakeSensorDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry_id)}, name="Food Intake")

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def last_reset(self) -> datetime | None:
        if not self.entity_description.resets_daily:
            return None
        return dt_util.as_utc(self.coordinator.data["day_start"])

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        attrs_fn = self.entity_description.attrs_fn
        return attrs_fn(self.coordinator.data) if attrs_fn else None
