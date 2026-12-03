"""The Food Intake integration."""

from __future__ import annotations

from datetime import date
from pathlib import Path
import shutil

import probatio

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import (
    COLORS,
    CONF_ACTIVE_ENERGY_ENTITY,
    DOMAIN,
    HEALTH_DEFAULT_LIMIT,
    MEDIA_DIR_ID,
    MAX_WEIGHT_KG,
    MEAL_DEFAULT_COUNT,
    MIN_WEIGHT_KG,
    SOURCES,
)
from .containers import CONTAINERS, FACTOR_RANGE
from .customfoods import PER_100
from .query import DEFAULT_METRICS, GROUPS, METRICS, SORTS
from .vessels import FIELDS as VESSEL_FIELDS, VESSEL_TYPES
from .coordinator import FoodIntakeConfigEntry, FoodIntakeCoordinator
from .http import FoodIntakeExportView, FoodIntakeLabelView, FoodIntakePhotoTextView, FoodIntakePhotoView
from .manager import FoodIntakeManager
from .recipes import TODAY_ENTITY
from .storage import FoodIntakeStore

PLATFORMS = [Platform.BUTTON, Platform.SENSOR, Platform.SWITCH]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_FOOD = probatio.All(cv.string, probatio.Length(min=1))
_KCAL = probatio.All(probatio.Coerce(int), probatio.Range(min=0))
_AMOUNT = probatio.All(probatio.Coerce(float), probatio.Range(min=0))
_WATER = probatio.All(probatio.Coerce(int), probatio.Range(min=0))
_COLOR = probatio.In(COLORS)
_BARCODE = probatio.All(cv.string, probatio.Match(r"^\d{8,14}$"))


def _food_or_code(data: dict) -> dict:
    # "barcode" is the old name of "code"; the code wins if both are given.
    if "barcode" in data:
        data.setdefault("code", data["barcode"])
        del data["barcode"]
    if "food" not in data and "code" not in data:
        raise probatio.Invalid("food or code is required")
    return data


_LOG_FIELDS = probatio.Schema(
    {
        probatio.Optional("food"): _FOOD,
        probatio.Optional("code"): _BARCODE,
        probatio.Optional("barcode"): _BARCODE,
        probatio.Optional("amount", default=1): _AMOUNT,
        probatio.Optional("unit", default="portion"): cv.string,
        probatio.Optional("kcal"): _KCAL,
        probatio.Optional("water_ml"): _WATER,
        probatio.Optional("color"): _COLOR,
        probatio.Optional("when"): cv.datetime,
        probatio.Optional("source", default="manual"): probatio.In(SOURCES),
        probatio.Optional("note"): cv.string,
        probatio.Optional("vessel_id"): cv.string,
        probatio.Optional("vessel"): cv.string,
        probatio.Optional("eating_out"): cv.boolean,
    }
)
LOG_SCHEMA = probatio.All(_LOG_FIELDS, _food_or_code)
SEARCH_FOOD_SCHEMA = probatio.Schema(
    {
        probatio.Required("query"): _FOOD,
        probatio.Optional("limit", default=6): probatio.All(probatio.Coerce(int), probatio.Range(min=1)),
    }
)
SUGGEST_MEAL_SCHEMA = probatio.Schema(
    {
        probatio.Optional("meal", default="auto"): probatio.In(("lunch", "dinner", "auto")),
        probatio.Optional("count", default=MEAL_DEFAULT_COUNT): probatio.All(probatio.Coerce(int), probatio.Range(min=1, max=3)),
    }
)
LOG_PHOTO_SCHEMA = probatio.Schema(
    {
        probatio.Required("before"): cv.string,
        probatio.Optional("after"): cv.string,
        probatio.Optional("note"): cv.string,
        probatio.Optional("source", default="photo"): probatio.In(SOURCES),
        probatio.Optional("confirm", default=False): cv.boolean,
    }
)
CONFIRM_PENDING_SCHEMA = probatio.Schema(
    {
        probatio.Optional("pending_id"): cv.string,
        probatio.Optional("discard", default=False): cv.boolean,
        probatio.Optional("food"): _FOOD,
        probatio.Optional("amount"): _AMOUNT,
        probatio.Optional("unit"): cv.string,
        probatio.Optional("kcal"): _KCAL,
        probatio.Optional("water_ml"): _WATER,
        probatio.Optional("color"): _COLOR,
    }
)
UPDATE_ENTRY_SCHEMA = probatio.Schema(
    {
        probatio.Required("entry_id"): cv.string,
        probatio.Optional("food"): _FOOD,
        probatio.Optional("amount"): _AMOUNT,
        probatio.Optional("unit"): cv.string,
        probatio.Optional("kcal"): _KCAL,
        probatio.Optional("water_ml"): _WATER,
        probatio.Optional("color"): _COLOR,
        probatio.Optional("when"): cv.datetime,
        probatio.Optional("note"): cv.string,
        probatio.Optional("recipe_id"): cv.string,  # empty clears
        probatio.Optional("vessel"): cv.string,
    }
)
DELETE_ENTRY_SCHEMA = probatio.Schema({probatio.Required("entry_id"): cv.string})
SET_CONTAINER_SCHEMA = probatio.Schema(
    {
        probatio.Required("container"): probatio.In(CONTAINERS),
        probatio.Optional("ml"): probatio.All(probatio.Coerce(int), probatio.Range(min=1)),
        probatio.Optional("factor"): probatio.All(
            probatio.Coerce(float), probatio.Range(min=FACTOR_RANGE[0], max=FACTOR_RANGE[1])
        ),
        probatio.Optional("reset", default=False): probatio.Any(cv.boolean, "learned"),
    }
)
_POSITIVE = probatio.All(probatio.Coerce(int), probatio.Range(min=1))
SET_VESSEL_SCHEMA = probatio.Schema(
    {
        probatio.Required("vessel_id"): cv.string,
        probatio.Optional("name"): probatio.All(cv.string, probatio.Length(min=1)),
        probatio.Optional("volume_ml"): _POSITIVE,
        probatio.Optional("content_g"): _POSITIVE,
        probatio.Optional("empty_g"): _POSITIVE,
        probatio.Optional("portion_factor"): probatio.All(
            probatio.Coerce(float), probatio.Range(min=FACTOR_RANGE[0], max=FACTOR_RANGE[1])
        ),
        probatio.Optional("reset", default=list): [probatio.In((*VESSEL_FIELDS, "name"))],
    }
)
ADD_VESSEL_SCHEMA = probatio.Schema(
    {
        probatio.Required("name"): probatio.All(cv.string, probatio.Length(min=1)),
        probatio.Optional("type", default="glass"): probatio.In(VESSEL_TYPES),
        probatio.Optional("volume_ml"): _POSITIVE,
        probatio.Optional("photo"): cv.string,
    }
)
MERGE_VESSELS_SCHEMA = probatio.Schema(
    {probatio.Required("source"): cv.string, probatio.Required("target"): cv.string}
)
LIST_VESSELS_SCHEMA = probatio.Schema({})
_NUMBER = probatio.All(probatio.Coerce(float), probatio.Range(min=0))
_PER_100_OPTIONAL = {probatio.Optional(key): probatio.Any(None, _NUMBER) for key in PER_100}
_PER_100_SAVE = {**{k: v for k, v in _PER_100_OPTIONAL.items() if k != "kcal"}, probatio.Required("kcal"): _NUMBER}
_SERVING = probatio.Any(
    None,
    {
        probatio.Required("amount"): probatio.All(probatio.Coerce(float), probatio.Range(min=0.1)),
        probatio.Required("unit"): probatio.In(("g", "ml")),
    },
)
_COMPONENT = {
    probatio.Required("ref_type"): probatio.In(("custom", "off")),
    probatio.Required("ref"): _FOOD,
    probatio.Optional("name"): cv.string,
    probatio.Required("amount"): probatio.All(probatio.Coerce(float), probatio.Range(min=0.01)),
    probatio.Required("unit"): probatio.In(("g", "ml", "piece", "serving")),
}
_TOTAL = {
    probatio.Required("amount"): probatio.All(probatio.Coerce(float), probatio.Range(min=1)),
    probatio.Required("unit"): probatio.In(("g", "ml")),
}
SAVE_FOOD_SCHEMA = probatio.Schema(
    {
        probatio.Optional("key"): _FOOD,
        probatio.Required("name"): _FOOD,
        probatio.Optional("aliases"): [cv.string],
        probatio.Optional("per_100"): _PER_100_SAVE,
        probatio.Optional("components"): [_COMPONENT],
        probatio.Optional("total"): probatio.Any(None, _TOTAL),
        probatio.Optional("refresh", default=False): cv.boolean,
        probatio.Optional("basis"): probatio.In(("g", "ml")),
        probatio.Optional("serving"): _SERVING,
        probatio.Optional("label_photo"): probatio.Any(None, cv.string),
        probatio.Optional("ref_photos"): [cv.string],
        probatio.Optional("visual_description"): probatio.Any(None, cv.string),
        probatio.Optional("source"): {
            probatio.Required("type"): probatio.In(("label", "off", "composite")),
            probatio.Optional("code"): cv.string,
        },
    }
)
UPDATE_FOOD_SCHEMA = probatio.Schema(
    {
        probatio.Required("key"): _FOOD,
        probatio.Optional("name"): _FOOD,
        probatio.Optional("aliases"): [cv.string],
        probatio.Optional("per_100"): _PER_100_OPTIONAL,
        probatio.Optional("basis"): probatio.In(("g", "ml")),
        probatio.Optional("serving"): _SERVING,
        probatio.Optional("visual_description"): probatio.Any(None, cv.string),
    }
)
DELETE_FOOD_SCHEMA = probatio.Schema({probatio.Required("key"): _FOOD})
RECIPE_NUTRITION_SCHEMA = probatio.Schema({probatio.Required("recipe_id"): _FOOD})
OFF_DRAFT_SCHEMA = probatio.Schema({probatio.Required("code"): _BARCODE})
MERGE_FOODS_SCHEMA = probatio.Schema(
    {probatio.Required("source_key"): cv.string, probatio.Required("target_key"): cv.string}
)
RENAME_FOOD_SCHEMA = probatio.Schema(
    {probatio.Required("key"): cv.string, probatio.Required("new_key"): cv.string}
)
QUERY_SCHEMA = probatio.Schema(
    {
        probatio.Optional("start"): cv.date,
        probatio.Optional("end"): cv.date,
        probatio.Optional("food_key"): probatio.Any(cv.string, [cv.string]),
        probatio.Optional("color"): _COLOR,
        probatio.Optional("source"): probatio.In(SOURCES),
        probatio.Optional("meal_with"): cv.string,
        probatio.Optional("group_by", default=["food"]): probatio.All(
            [probatio.In(GROUPS)], probatio.Length(min=1, max=2)
        ),
        probatio.Optional("metrics", default=list(DEFAULT_METRICS)): [probatio.In(METRICS)],
        probatio.Optional("sort", default="count"): probatio.In(SORTS),
        probatio.Optional("limit", default=20): probatio.All(
            probatio.Coerce(int), probatio.Range(min=1, max=500)
        ),
    }
)
FOOD_REPORT_SCHEMA = probatio.Schema(
    {
        probatio.Required("food_key"): cv.string,
        probatio.Optional("start"): cv.date,
        probatio.Optional("end"): cv.date,
    }
)
FORGET_CORRECTION_SCHEMA = probatio.Schema(
    {
        probatio.Optional("index"): probatio.All(probatio.Coerce(int), probatio.Range(min=0)),
        probatio.Optional("ts"): cv.string,
    }
)
STATUS_SCHEMA = probatio.Schema({probatio.Optional("date"): cv.date})
SET_DAY_LOGGED_SCHEMA = probatio.Schema(
    {probatio.Optional("date"): cv.date, probatio.Required("logged"): cv.boolean}
)
SET_DAY_SICK_SCHEMA = probatio.Schema(
    {probatio.Optional("date"): cv.date, probatio.Required("sick"): cv.boolean}
)
HEALTH_PENDING_SCHEMA = probatio.Schema(
    {
        probatio.Optional("limit", default=HEALTH_DEFAULT_LIMIT): probatio.All(
            probatio.Coerce(int), probatio.Range(min=1)
        )
    }
)
HEALTH_MARK_SYNCED_SCHEMA = probatio.Schema({probatio.Required("ids"): [cv.string]})
_MEAL_ITEM = {
    probatio.Required("food"): _FOOD,
    probatio.Optional("amount", default=1): probatio.All(probatio.Coerce(float), probatio.Range(min=0.01)),
    probatio.Optional("unit", default="portion"): cv.string,
    probatio.Optional("kcal"): _KCAL,
    probatio.Optional("protein_g"): probatio.All(probatio.Coerce(float), probatio.Range(min=0)),
    probatio.Optional("water_ml"): _WATER,
    probatio.Optional("color"): _COLOR,
}
SAVE_MEAL_SCHEMA = probatio.Schema(
    {
        probatio.Optional("key"): _FOOD,
        probatio.Required("name"): _FOOD,
        probatio.Optional("aliases"): [cv.string],
        probatio.Optional("items"): probatio.All([_MEAL_ITEM], probatio.Length(min=1)),
        probatio.Optional("visual_description"): probatio.Any(None, cv.string),
    }
)
DELETE_MEAL_SCHEMA = probatio.Schema({probatio.Required("meal"): _FOOD})
RENAME_MEAL_SCHEMA = probatio.Schema({probatio.Required("meal"): _FOOD, probatio.Required("new_name"): _FOOD})
LOG_MEAL_SCHEMA = probatio.Schema(
    {
        probatio.Required("meal"): _FOOD,
        probatio.Optional("scale", default=1): probatio.All(probatio.Coerce(float), probatio.Range(min=0.1, max=5)),
        probatio.Optional("when"): cv.datetime,
        probatio.Optional("source", default="manual"): probatio.In(SOURCES),
    }
)
LOG_WEIGHT_SCHEMA = probatio.Schema(
    {
        probatio.Required("kg"): probatio.All(
            probatio.Coerce(float), probatio.Range(min=MIN_WEIGHT_KG, max=MAX_WEIGHT_KG)
        ),
        probatio.Optional("when"): cv.datetime,
        probatio.Optional("source", default="manual"): probatio.In(SOURCES),
    }
)
DAY_RANGE_SCHEMA = probatio.Schema(
    {probatio.Optional("start"): cv.date, probatio.Optional("end"): cv.date}
)
MACROS_SCHEMA = probatio.Schema(
    {probatio.Optional("start"): cv.date, probatio.Optional("end"): cv.date, probatio.Optional("fill", default=True): cv.boolean}
)
LIST_ENTRIES_SCHEMA = probatio.Schema(
    {probatio.Optional("start"): cv.date, probatio.Optional("end"): cv.date}
)


def _manager(hass: HomeAssistant) -> FoodIntakeManager:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError("Food Intake is not set up or not loaded")
    return entries[0].runtime_data.manager


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services and the upload endpoint."""

    async def log(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_log(**call.data)

    async def log_photo(call: ServiceCall) -> ServiceResponse:
        d = call.data
        return await _manager(hass).async_log_photo(
            d["before"], d.get("after"), d.get("note"), d["source"], d["confirm"]
        )

    async def confirm_pending(call: ServiceCall) -> ServiceResponse:
        fixes = {k: v for k, v in call.data.items() if k not in ("pending_id", "discard")}
        return await _manager(hass).async_confirm_pending(
            call.data.get("pending_id"), call.data["discard"], fixes
        )

    async def update_entry(call: ServiceCall) -> ServiceResponse:
        changes = {k: v for k, v in call.data.items() if k != "entry_id"}
        return await _manager(hass).async_update_entry(call.data["entry_id"], changes)

    async def delete_entry(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_delete_entry(call.data["entry_id"])

    async def status(call: ServiceCall) -> ServiceResponse:
        day: date | None = call.data.get("date")
        return await _manager(hass).async_status(day, compute_snack=True)

    async def list_entries(call: ServiceCall) -> ServiceResponse:
        return _manager(hass).list_entries(call.data.get("start"), call.data.get("end"))

    async def set_day_logged(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_set_day_logged(call.data.get("date"), call.data["logged"])

    async def set_day_sick(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_set_day_sick(call.data.get("date"), call.data["sick"])

    async def set_container(call: ServiceCall) -> ServiceResponse:
        d = call.data
        return await _manager(hass).async_set_container(
            d["container"], d.get("ml"), d.get("factor"), d["reset"]
        )

    async def set_vessel(call: ServiceCall) -> ServiceResponse:
        values = {k: v for k, v in call.data.items() if k not in ("vessel_id", "reset")}
        return await _manager(hass).async_set_vessel(call.data["vessel_id"], values, call.data["reset"])

    async def add_vessel(call: ServiceCall) -> ServiceResponse:
        d = call.data
        return await _manager(hass).async_add_vessel(d["name"], d["type"], d.get("volume_ml"), d.get("photo"))

    async def merge_vessels(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_merge_vessels(call.data["source"], call.data["target"])

    async def list_vessels(call: ServiceCall) -> ServiceResponse:
        return _manager(hass).list_vessels()

    async def protein_plan(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_protein_plan()

    async def recipe_nutrition(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_recipe_nutrition(call.data["recipe_id"])

    async def list_foods(call: ServiceCall) -> ServiceResponse:
        return _manager(hass).list_foods()

    async def save_food(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_save_food(dict(call.data))

    async def off_draft(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_off_draft(call.data["code"])

    async def update_food(call: ServiceCall) -> ServiceResponse:
        changes = {k: v for k, v in call.data.items() if k != "key"}
        return await _manager(hass).async_update_food(call.data["key"], changes)

    async def delete_food(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_delete_food(call.data["key"])

    async def merge_foods(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_merge_foods(call.data["source_key"], call.data["target_key"])

    async def rename_food(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_rename_food(call.data["key"], call.data["new_key"])

    async def query(call: ServiceCall) -> ServiceResponse:
        d = call.data
        keys = d.get("food_key")
        return _manager(hass).query(
            d.get("start"), d.get("end"),
            food_keys=[keys] if isinstance(keys, str) else keys,
            color=d.get("color"), source=d.get("source"), meal_with=d.get("meal_with"),
            group_by=d["group_by"], metrics=d["metrics"], sort=d["sort"], limit=d["limit"],
        )

    async def food_report(call: ServiceCall) -> ServiceResponse:
        d = call.data
        return _manager(hass).food_report(d["food_key"], d.get("start"), d.get("end"))

    async def list_corrections(call: ServiceCall) -> ServiceResponse:
        return _manager(hass).list_corrections()

    async def forget_correction(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_forget_correction(call.data.get("index"), call.data.get("ts"))

    async def suggest_snack(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_suggest_snack()

    async def suggest_meal(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_suggest_meal(call.data["meal"], call.data["count"])

    async def search_food(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_search_food(call.data["query"], call.data["limit"])

    async def macros(call: ServiceCall) -> ServiceResponse:
        d = call.data
        return await _manager(hass).async_macros(d.get("start"), d.get("end"), d["fill"])

    async def daily_summary(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_daily_summary(call.data.get("start"), call.data.get("end"))

    async def export_csv(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_export_csv(call.data.get("start"), call.data.get("end"))

    async def health_pending(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_health_pending(call.data["limit"])

    async def health_mark_synced(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_health_mark_synced(call.data["ids"])

    async def log_weight(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_log_weight(call.data["kg"], call.data.get("when"), call.data["source"])

    async def list_meals(call: ServiceCall) -> ServiceResponse:
        return _manager(hass).list_meals()

    async def save_meal(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_save_meal(dict(call.data))

    async def delete_meal(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_delete_meal(call.data["meal"])

    async def rename_meal(call: ServiceCall) -> ServiceResponse:
        return await _manager(hass).async_rename_meal(call.data["meal"], call.data["new_name"])

    async def log_meal(call: ServiceCall) -> ServiceResponse:
        d = call.data
        return await _manager(hass).async_log_meal(d["meal"], d.get("when"), d["scale"], d["source"])

    optional = SupportsResponse.OPTIONAL
    only = SupportsResponse.ONLY
    for name, handler, schema, response in (
        ("log", log, LOG_SCHEMA, optional),
        ("log_photo", log_photo, LOG_PHOTO_SCHEMA, optional),
        ("confirm_pending", confirm_pending, CONFIRM_PENDING_SCHEMA, optional),
        ("update_entry", update_entry, UPDATE_ENTRY_SCHEMA, optional),
        ("delete_entry", delete_entry, DELETE_ENTRY_SCHEMA, optional),
        ("status", status, STATUS_SCHEMA, only),
        ("list_entries", list_entries, LIST_ENTRIES_SCHEMA, only),
        ("macros", macros, MACROS_SCHEMA, only),
        ("search_food", search_food, SEARCH_FOOD_SCHEMA, only),
        ("set_day_logged", set_day_logged, SET_DAY_LOGGED_SCHEMA, optional),
        ("set_day_sick", set_day_sick, SET_DAY_SICK_SCHEMA, optional),
        ("set_container", set_container, SET_CONTAINER_SCHEMA, optional),
        ("set_vessel", set_vessel, SET_VESSEL_SCHEMA, optional),
        ("add_vessel", add_vessel, ADD_VESSEL_SCHEMA, optional),
        ("merge_vessels", merge_vessels, MERGE_VESSELS_SCHEMA, optional),
        ("list_vessels", list_vessels, LIST_VESSELS_SCHEMA, only),
        ("recipe_nutrition", recipe_nutrition, RECIPE_NUTRITION_SCHEMA, only),
        ("protein_plan", protein_plan, LIST_VESSELS_SCHEMA, only),
        ("list_foods", list_foods, LIST_VESSELS_SCHEMA, only),
        ("save_food", save_food, SAVE_FOOD_SCHEMA, optional),
        ("off_draft", off_draft, OFF_DRAFT_SCHEMA, only),
        ("update_food", update_food, UPDATE_FOOD_SCHEMA, optional),
        ("delete_food", delete_food, DELETE_FOOD_SCHEMA, optional),
        ("merge_foods", merge_foods, MERGE_FOODS_SCHEMA, optional),
        ("rename_food", rename_food, RENAME_FOOD_SCHEMA, optional),
        ("query", query, QUERY_SCHEMA, only),
        ("food_report", food_report, FOOD_REPORT_SCHEMA, only),
        ("list_corrections", list_corrections, LIST_VESSELS_SCHEMA, only),
        ("forget_correction", forget_correction, FORGET_CORRECTION_SCHEMA, optional),
        ("suggest_snack", suggest_snack, LIST_VESSELS_SCHEMA, only),
        ("suggest_meal", suggest_meal, SUGGEST_MEAL_SCHEMA, only),
        ("daily_summary", daily_summary, DAY_RANGE_SCHEMA, only),
        ("export_csv", export_csv, DAY_RANGE_SCHEMA, optional),
        ("health_pending", health_pending, HEALTH_PENDING_SCHEMA, only),
        ("health_mark_synced", health_mark_synced, HEALTH_MARK_SYNCED_SCHEMA, optional),
        ("log_weight", log_weight, LOG_WEIGHT_SCHEMA, optional),
        ("list_meals", list_meals, LIST_VESSELS_SCHEMA, only),
        ("save_meal", save_meal, SAVE_MEAL_SCHEMA, optional),
        ("delete_meal", delete_meal, DELETE_MEAL_SCHEMA, optional),
        ("rename_meal", rename_meal, RENAME_MEAL_SCHEMA, optional),
        ("log_meal", log_meal, LOG_MEAL_SCHEMA, optional),
    ):
        hass.services.async_register(
            DOMAIN, name, handler, schema=schema, supports_response=response
        )
    hass.http.register_view(FoodIntakePhotoView())
    hass.http.register_view(FoodIntakePhotoTextView())
    hass.http.register_view(FoodIntakeLabelView())
    hass.http.register_view(FoodIntakeExportView())
    return True


def _copy_photos(source: Path, target: Path) -> None:
    """Copy (never move) the photos from the old media folder; files already there stay."""
    for path in source.rglob("*"):
        destination = target / path.relative_to(source)
        if path.is_file() and not destination.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)


async def async_setup_entry(hass: HomeAssistant, entry: FoodIntakeConfigEntry) -> bool:
    """Set up Food Intake from a config entry."""
    store = FoodIntakeStore(hass)
    await store.async_load()
    if MEDIA_DIR_ID not in hass.config.media_dirs:  # once per start, not on every reload
        # The config folder is in the Home Assistant backup, /media is not.
        folder = Path(hass.config.path(MEDIA_DIR_ID))
        await hass.async_add_executor_job(folder.mkdir, 0o777, True, True)
        if old_root := hass.config.media_dirs.get("local"):
            await hass.async_add_executor_job(_copy_photos, Path(old_root) / MEDIA_DIR_ID, folder)
            await store.async_rewrite_photo_ids(
                f"media-source://media_source/local/{MEDIA_DIR_ID}/",
                f"media-source://media_source/{MEDIA_DIR_ID}/",
            )
        hass.config.media_dirs[MEDIA_DIR_ID] = str(folder)
    manager = FoodIntakeManager(hass, entry, store)
    await manager.async_backfill()
    coordinator = FoodIntakeCoordinator(hass, entry, manager)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    coordinator.async_track_day_boundary()
    coordinator.async_track_plan()
    coordinator.async_track_entity(
        {**entry.data, **entry.options}[CONF_ACTIVE_ENERGY_ENTITY]
    )
    coordinator.async_track_entity(TODAY_ENTITY)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    entry.async_on_unload(manager.cancel_macros)
    return True


async def _async_options_updated(hass: HomeAssistant, entry: FoodIntakeConfigEntry) -> None:
    """Reload when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: FoodIntakeConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
