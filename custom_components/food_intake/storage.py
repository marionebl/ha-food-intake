"""Persistent storage for entries, the recipe kcal cache and the stored TDEE."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
import uuid

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import foodkeys
from .health import WEIGHT_PREFIX, entry_items
from .const import STORAGE_KEY, STORAGE_VERSION


def make_entry(
    *,
    food: str,
    kcal: int,
    color: str,
    source: str,
    amount: float = 1.0,
    unit: str = "portion",
    ts: datetime | None = None,
    recipe_id: str | None = None,
    confidence: str | None = None,
    note: str | None = None,
    photos: list[str] | None = None,
    barcode: str | None = None,
    source_db: str | None = None,
    water_ml: int = 0,
    vessel_id: str | None = None,
    food_key: str | None = None,
    protein_g: float | None = None,
    eating_out: bool = False,
) -> dict[str, Any]:
    """Build a new entry dict."""
    entry = {
        "id": str(uuid.uuid4()),
        "ts": dt_util.as_local(ts or dt_util.now()).isoformat(),
        "food": food,
        "amount": float(amount),
        "unit": unit,
        "kcal": int(kcal),
        "color": color,
        "source": source,
        "recipe_id": recipe_id,
        "confidence": confidence,
        "note": note,
        "photos": list(photos or []),
        "water_ml": int(water_ml),
        "vessel_id": vessel_id,
        "food_key": food_key or foodkeys.base_key(food),
        "meal_id": None,
        "eating_out": eating_out,
        "health_synced": False,
    }
    if protein_g is not None:
        entry["protein_g"] = protein_g
    if barcode:
        entry["barcode"] = barcode
        entry["source_db"] = source_db
    return entry


PENDING_MAX_AGE = timedelta(hours=2)
PENDING_KEEP = 5
CORRECTIONS_KEEP = 50


def _ts(entry: dict[str, Any]) -> datetime:
    parsed = dt_util.parse_datetime(entry["ts"])
    assert parsed is not None
    return parsed


class FoodIntakeStore:
    """Entries, recipe and product caches and the last stored TDEE."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._entries: list[dict[str, Any]] = []
        self._recipes: dict[str, dict[str, Any]] = {}
        self._products: dict[str, dict[str, Any]] = {}
        self.excluded_days: set[date] = set()
        self.sick_days: set[date] = set()
        self.days_log: dict[str, dict[str, Any]] = {}
        self.tdee: dict[str, Any] | None = None
        self._pending: list[dict[str, Any]] = []  # oldest first
        self.corrections: list[dict[str, Any]] = []  # oldest first
        self.container_settings: dict[str, dict[str, Any]] = {}  # set by Mario
        self.vessels: dict[str, dict[str, Any]] = {}  # the registry, by id
        self.foods: dict[str, dict[str, Any]] = {}  # key -> {"aliases": [...]}
        self.standard_meals: dict[str, dict[str, Any]] = {}
        self._weights: list[dict[str, Any]] = []

    async def async_load(self) -> None:
        """Load from disk."""
        data = await self._store.async_load() or {}
        self._entries = data.get("entries", [])
        self._recipes = data.get("recipes", {})
        self._products = data.get("products", {})
        self.days_log = data.get("days_log", {})
        # Data from before water tracking has no water.
        for item in [*self._entries, *self.days_log.values()]:
            item.setdefault("water_ml", 0)
        for entry in self._entries:
            entry.setdefault("vessel_id", None)
            # Entries from before the outbox are not sent to Health.
            entry.setdefault("health_synced", True)
        self._weights = data.get("weights", [])
        for weight in self._weights:
            weight.setdefault("health_synced", True)
        self.excluded_days = {date.fromisoformat(d) for d in data.get("excluded_days", [])}
        self.sick_days = {date.fromisoformat(d) for d in data.get("sick_days", [])}
        self.tdee = data.get("tdee")
        self._pending = list(reversed(data.get("pending", [])))  # stored newest first
        self.corrections = data.get("corrections", [])
        self.container_settings = data.get("container_settings", {})
        self.vessels = data.get("vessels", {})
        self.foods = data.get("foods", {})
        self.standard_meals = data.get("standard_meals", {})

    async def async_rewrite_photo_ids(self, old: str, new: str) -> None:
        """Swap the prefix of every stored photo id; saves only when something changed."""
        changed = False

        def swap(ids: list[str]) -> None:
            nonlocal changed
            for i, value in enumerate(ids):
                if value.startswith(old):
                    ids[i] = new + value[len(old):]
                    changed = True

        # Photo ids sit in entries, open proposals, vessels and custom foods.
        for record in [*self._entries, *self._pending, *self.vessels.values()]:
            swap(record.get("photos", []))
        for food in self.foods.values():
            swap(food.get("ref_photos") or [])
            if isinstance(food.get("label_photo"), str) and food["label_photo"].startswith(old):
                food["label_photo"] = new + food["label_photo"][len(old):]
                changed = True
        if changed:
            await self._async_save()

    async def async_save(self) -> None:
        """Write everything to disk."""
        await self._async_save()

    async def _async_save(self) -> None:
        await self._store.async_save(
            {
                "entries": self._entries,
                "recipes": self._recipes,
                "products": self._products,
                "days_log": self.days_log,
                "excluded_days": sorted(d.isoformat() for d in self.excluded_days),
                "sick_days": sorted(d.isoformat() for d in self.sick_days),
                "tdee": self.tdee,
                "pending": self._fresh_pending(),
                "corrections": self.corrections,
                "container_settings": self.container_settings,
                "vessels": self.vessels,
                "foods": self.foods,
                "standard_meals": self.standard_meals,
                "weights": self._weights,
            }
        )

    def _fresh_pending(self) -> list[dict[str, Any]]:
        """Open proposals, newest first, without the expired ones."""
        cutoff = dt_util.now() - PENDING_MAX_AGE
        fresh = [p for p in reversed(self._pending) if _ts(p) >= cutoff]
        return sorted(fresh, key=_ts, reverse=True)

    def pending(self) -> list[dict[str, Any]]:
        """Open photo proposals, newest first."""
        return self._fresh_pending()

    async def async_add_pending(self, proposal: dict[str, Any]) -> None:
        """Keep a proposal; only the newest few stay."""
        self._pending = [*reversed(self._fresh_pending()), proposal]
        self._pending = list(reversed(self._fresh_pending()[:PENDING_KEEP]))
        await self._async_save()

    async def async_add_correction(self, record: dict[str, Any]) -> None:
        """Remember what Mario changed in a proposal; only the newest are kept."""
        self.corrections = [*self.corrections, record][-CORRECTIONS_KEEP:]
        await self._async_save()

    async def async_set_container_settings(self, settings: dict[str, dict[str, Any]]) -> None:
        """Replace the container sizes Mario set."""
        self.container_settings = settings
        await self._async_save()

    async def async_remove_corrections(self, positions: set[int]) -> None:
        """Forget the corrections at these list positions."""
        self.corrections = [c for i, c in enumerate(self.corrections) if i not in positions]
        await self._async_save()

    async def async_remove_pending(self, pending_id: str) -> None:
        """Drop a proposal."""
        self._pending = [p for p in reversed(self._fresh_pending()) if p["id"] != pending_id]
        await self._async_save()

    @property
    def entries(self) -> list[dict[str, Any]]:
        """All entries, oldest first."""
        return sorted(self._entries, key=_ts)

    def get_entry(self, entry_id: str) -> dict[str, Any] | None:
        """Return one entry or None."""
        return next((e for e in self._entries if e["id"] == entry_id), None)

    def entries_between(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """Entries with start <= ts < end, oldest first."""
        return [e for e in self.entries if start <= _ts(e) < end]

    async def async_add_entry(self, entry: dict[str, Any]) -> None:
        """Store a new entry."""
        if not entry_items(entry):
            entry["health_synced"] = True  # nothing to write to Health
        self._entries.append(entry)
        await self._async_save()

    async def async_update_entry(
        self, entry_id: str, changes: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Apply changes to an entry. Returns the entry, or None if unknown."""
        entry = self.get_entry(entry_id)
        if entry is None:
            return None
        entry.update(changes)
        await self._async_save()
        return entry

    async def async_delete_entry(self, entry_id: str) -> bool:
        """Remove an entry. Returns False if it did not exist."""
        entry = self.get_entry(entry_id)
        if entry is None:
            return False
        self._entries.remove(entry)
        await self._async_save()
        return True

    @property
    def weights(self) -> list[dict[str, Any]]:
        """All weight records, oldest first."""
        return sorted(self._weights, key=_ts)

    async def async_add_weight(self, weight: dict[str, Any]) -> None:
        """Store a weight record."""
        self._weights.append(weight)
        await self._async_save()

    async def async_sync_empty_entries(self, entry_ids: list[str]) -> None:
        """Mark entries that have nothing to write to Health as synced."""
        for entry_id in entry_ids:
            if (entry := self.get_entry(entry_id)) is not None:
                entry["health_synced"] = True
        await self._async_save()

    async def async_mark_health(self, ids: list[str]) -> int:
        """Mark Health items as synced; returns how many ids named an existing item."""
        marked = 0
        by_weight = {f"{WEIGHT_PREFIX}{w['id']}": w for w in self._weights}
        touched: dict[str, set[str]] = {}
        for item_id in ids:
            if item_id in by_weight:
                by_weight[item_id]["health_synced"] = True
                marked += 1
                continue
            entry_id, _, _ = item_id.rpartition(":")
            entry = self.get_entry(entry_id)
            if entry is not None and item_id in {i["id"] for i in entry_items(entry)}:
                touched.setdefault(entry_id, set()).add(item_id)
                marked += 1
        for entry_id, done in touched.items():
            entry = self.get_entry(entry_id)
            assert entry is not None
            if entry["health_synced"]:
                continue
            done |= set(entry.get("health_marked", []))
            if {i["id"] for i in entry_items(entry)} <= done:
                entry["health_synced"] = True
                entry.pop("health_marked", None)
            else:
                entry["health_marked"] = sorted(done)
        if marked:
            await self._async_save()
        return marked

    @property
    def recipes(self) -> dict[str, dict[str, Any]]:
        """Cached kcal estimates by recipe id."""
        return self._recipes

    def get_recipe(self, recipe_id: str) -> dict[str, Any] | None:
        """Cached kcal estimate of a recipe."""
        return self._recipes.get(recipe_id)

    async def async_set_recipe(
        self,
        recipe_id: str,
        *,
        title: str,
        kcal_per_serving: int,
        color: str,
        protein_g: float | None = None,
        carbs_g: float | None = None,
        fat_g: float | None = None,
        ingredients_hash: str | None = None,
    ) -> None:
        """Cache the nutrition estimate of a recipe."""
        self._recipes[recipe_id] = {
            "title": title,
            "kcal_per_serving": kcal_per_serving,
            "protein_g": protein_g,
            "carbs_g": carbs_g,
            "fat_g": fat_g,
            "color": color,
            "ingredients_hash": ingredients_hash,
            "estimated_at": dt_util.now().isoformat(),
        }
        await self._async_save()

    async def async_set_day_rows(self, rows: dict[date, dict[str, Any]]) -> None:
        """Store daily log rows (one save)."""
        for day, row in rows.items():
            self.days_log[day.isoformat()] = row
        await self._async_save()

    def is_logged(self, day: date) -> bool:
        """False for days marked as not fully logged."""
        return day not in self.excluded_days

    async def async_set_day_logged(self, day: date, logged: bool) -> None:
        """Mark a tracker day as fully logged or not."""
        if logged:
            self.excluded_days.discard(day)
        else:
            self.excluded_days.add(day)
        await self._async_save()

    def is_sick(self, day: date) -> bool:
        """True for days marked as sick days."""
        return day in self.sick_days

    async def async_set_day_sick(self, day: date, sick: bool) -> None:
        """Mark a tracker day as a sick day or not."""
        if sick:
            self.sick_days.add(day)
        else:
            self.sick_days.discard(day)
        await self._async_save()

    def get_product(self, barcode: str) -> dict[str, Any] | None:
        """Cached Open Food Facts product."""
        return self._products.get(barcode)

    async def async_set_product(self, barcode: str, product: dict[str, Any]) -> None:
        """Cache an Open Food Facts product; it never expires."""
        self._products[barcode] = product
        await self._async_save()

    async def async_set_tdee(self, tdee: dict[str, Any]) -> None:
        """Store the last TDEE together with the day it was computed."""
        self.tdee = tdee
        await self._async_save()
