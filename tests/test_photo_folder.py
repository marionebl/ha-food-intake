"""Photos live in the config folder (in the backup); old ones are copied over once."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from homeassistant.core import HomeAssistant

from homeassistant.components.media_source import async_resolve_media

from custom_components.food_intake import vessels
from custom_components.food_intake.storage import make_entry

from pytest_homeassistant_custom_component.common import MockConfigEntry

OLD = "media-source://media_source/local/food_intake"
NEW = "media-source://media_source/food_intake"


@pytest.fixture
def old_photos(media_dir: Path) -> Path:
    """Photos from before the move, in the local media folder."""
    folder = media_dir / "food_intake"
    (folder / "2026-11-01").mkdir(parents=True)
    (folder / "foods").mkdir()
    (folder / "2026-11-01" / "a.jpg").write_bytes(b"meal")
    (folder / "foods" / "l.jpg").write_bytes(b"label")
    (folder / "foods" / "p.jpg").write_bytes(b"prepared")
    return folder


def seed(hass_storage: dict) -> None:
    entry = make_entry(food="soup", kcal=300, color="green", source="manual", photos=[f"{OLD}/2026-11-01/a.jpg"])
    vessel = vessels.create("glass", "my glass", "2026-11-01T12:00:00+01:00", f"{OLD}/2026-11-01/a.jpg")
    hass_storage["food_intake"] = {
        "version": 1, "minor_version": 1, "key": "food_intake",
        "data": {
            "entries": [entry],
            "vessels": {"v1": vessel},
            "foods": {
                "oats": {
                    "aliases": ["oats"], "basis": "g", "serving": None, "visual_description": None,
                    "label_photo": f"{OLD}/foods/l.jpg", "ref_photos": [f"{OLD}/foods/p.jpg", "other://x"],
                    "source": {"type": "label"},
                }
            },
        },
    }


async def test_the_photos_are_copied_and_the_ids_rewritten_once(
    recorder_mock: Any, enable_custom_integrations: None, hass: HomeAssistant, hass_storage: dict,
    ai: Any, weights: list, active: dict, media_dir: Path, old_photos: Path, photo_dir: Path,
    clock: Any, entry: MockConfigEntry,
) -> None:
    seed(hass_storage)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert (photo_dir / "2026-11-01" / "a.jpg").read_bytes() == b"meal"
    assert (photo_dir / "foods" / "l.jpg").read_bytes() == b"label"
    assert (old_photos / "2026-11-01" / "a.jpg").read_bytes() == b"meal"  # the original stays
    assert hass.config.media_dirs["food_intake"] == str(photo_dir)

    store = entry.runtime_data.manager.store
    assert store.entries[0]["photos"] == [f"{NEW}/2026-11-01/a.jpg"]
    assert store.vessels["v1"]["photos"] == [f"{NEW}/2026-11-01/a.jpg"]
    assert store.foods["oats"]["label_photo"] == f"{NEW}/foods/l.jpg"
    assert store.foods["oats"]["ref_photos"] == [f"{NEW}/foods/p.jpg", "other://x"]
    resolved = await async_resolve_media(hass, store.foods["oats"]["label_photo"], None)
    assert resolved.url.startswith("/media/food_intake/foods/l.jpg")

    saved = copy.deepcopy(hass_storage["food_intake"]["data"])
    assert saved["foods"]["oats"]["label_photo"] == f"{NEW}/foods/l.jpg"

    # A photo that was changed in the new folder is not overwritten; a second run (a restart) changes nothing.
    assert await hass.config_entries.async_unload(entry.entry_id)
    del hass.config.media_dirs["food_intake"]
    (photo_dir / "foods" / "l.jpg").write_bytes(b"edited")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (photo_dir / "foods" / "l.jpg").read_bytes() == b"edited"
    assert sorted(p.name for p in photo_dir.rglob("*.jpg")) == ["a.jpg", "l.jpg", "p.jpg"]
    assert hass_storage["food_intake"]["data"] == saved
