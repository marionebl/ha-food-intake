"""HTTP endpoint for the iOS Shortcut."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import uuid

from aiohttp import web

from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .const import DOMAIN, MAX_UPLOAD_BYTES, MEDIA_SUBDIR, PHOTO_URL

EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png"}
_CHUNK = 64 * 1024


def _save(root: str, day: str, files: dict[str, tuple[bytes, str]]) -> dict[str, str]:
    """Write the images; returns each field's media-source path relative to the root."""
    folder = Path(root) / MEDIA_SUBDIR / day
    folder.mkdir(parents=True, exist_ok=True)
    stem = str(uuid.uuid4())
    saved = {}
    for field, (data, content_type) in files.items():
        name = f"{stem}-{field}.{EXTENSIONS[content_type]}"
        (folder / name).write_bytes(data)
        saved[field] = f"{MEDIA_SUBDIR}/{day}/{name}"
    return saved


class FoodIntakePhotoView(HomeAssistantView):
    """POST before/after photos, get the logged entry back."""

    url = PHOTO_URL
    name = "api:food_intake:photo"
    requires_auth = True

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app[KEY_HASS]
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            return self.json_message("Food Intake is not loaded", 503)

        if not request.content_type.startswith("multipart/"):
            return self.json_message("Send multipart/form-data", 400)

        files: dict[str, tuple[bytes, str]] = {}
        note: str | None = None
        error: web.Response | None = None
        reader = await request.multipart()
        # Read the whole body even after an error so the client can finish sending.
        while (part := await reader.next()) is not None:
            if part.name == "note":
                note = (await part.text()).strip() or None
            elif part.name in ("before", "after"):
                content_type = part.headers.get("Content-Type", "").split(";")[0].strip().lower()
                data = bytearray()
                too_big = False
                while chunk := await part.read_chunk(_CHUNK):
                    if len(data) + len(chunk) > MAX_UPLOAD_BYTES:
                        too_big = True
                    elif not too_big:
                        data += chunk
                if content_type not in EXTENSIONS:
                    error = error or self.json_message(f"{part.name}: unsupported content type", 400)
                elif too_big:
                    error = error or self.json_message(f"{part.name}: file is larger than 15 MB", 413)
                else:
                    files[part.name] = (bytes(data), content_type)
        if error:
            return error
        if "before" not in files:
            return self.json_message("Field 'before' (image) is required", 400)

        root = hass.config.media_dirs.get("local")
        if root is None:
            return self.json_message("No local media directory is configured", 500)
        day = dt_util.now().date().isoformat()
        saved = await hass.async_add_executor_job(_save, root, day, files)

        manager = entries[0].runtime_data.manager
        try:
            result: dict[str, Any] = await manager.async_log_photo(
                f"media-source://media_source/local/{saved['before']}",
                f"media-source://media_source/local/{saved['after']}" if "after" in saved else None,
                note,
                "shortcut",
            )
        except HomeAssistantError as err:
            return self.json({"error": str(err)}, 500)
        return self.json(result)
