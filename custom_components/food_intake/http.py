"""HTTP endpoint for the iOS Shortcut."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any
import uuid

from aiohttp import web

from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .const import DOMAIN, EXPORT_URL, LABEL_URL, MAX_UPLOAD_BYTES, MEDIA_SUBDIR, PHOTO_TEXT_TOPICS, PHOTO_TEXT_URL, PHOTO_URL, SOURCES
from .daily_log import daily_csv, entries_csv
from .images import downscale

EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/heic": "heic", "image/heif": "heif"}
_CHUNK = 64 * 1024


def _save(root: str, day: str, data: bytes, content_type: str) -> str:
    """Write the downscaled JPEG, or the original if it cannot be read; returns the path under the root."""
    folder = Path(root) / MEDIA_SUBDIR / day
    folder.mkdir(parents=True, exist_ok=True)
    small = downscale(data)
    name = f"{uuid.uuid4()}.{'jpg' if small is not None else EXTENSIONS[content_type]}"
    (folder / name).write_bytes(data if small is None else small)
    return f"{MEDIA_SUBDIR}/{day}/{name}"


class FoodIntakePhotoView(HomeAssistantView):
    """POST one photo, get a proposal back (or the logged entry with confirm=true)."""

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

        photo: tuple[bytes, str] | None = None
        note: str | None = None
        confirm = auto = False
        source = "shortcut"
        error: web.Response | None = None
        reader = await request.multipart()
        # Read the whole body even after an error so the client can finish sending.
        while (part := await reader.next()) is not None:
            if part.name == "confirm":
                confirm = (await part.text()).strip().lower() in ("true", "1", "yes")
            elif part.name == "auto":
                auto = (await part.text()).strip().lower() in ("true", "1", "yes")
            elif part.name == "source":
                source = (await part.text()).strip()
                if source not in SOURCES:
                    error = error or self.json_message(f"source: must be one of {', '.join(SOURCES)}", 400)
            elif part.name == "note":
                note = (await part.text()).strip() or None
            elif part.name == "photo":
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
                    photo = (bytes(data), content_type)
        if error:
            return error
        if photo is None:
            return self.json_message("Field 'photo' (image) is required", 400)

        root = hass.config.media_dirs.get("local")
        if root is None:
            return self.json_message("No local media directory is configured", 500)
        day = dt_util.now().date().isoformat()
        saved = await hass.async_add_executor_job(_save, root, day, *photo)

        manager = entries[0].runtime_data.manager
        try:
            result: dict[str, Any] = await manager.async_log_photo(
                f"media-source://media_source/local/{saved}",
                None,
                note,
                source,
                confirm,
                auto=auto,
            )
        except HomeAssistantError as err:
            return self.json({"error": str(err)}, 500)
        return self.json(result)


class FoodIntakePhotoTextView(HomeAssistantView):
    """POST a photo and a topic, get the text the AI reads from it; nothing is logged."""

    url = PHOTO_TEXT_URL
    name = "api:food_intake:photo_text"
    requires_auth = True

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app[KEY_HASS]
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            return self.json_message("Food Intake is not loaded", 503)
        if not request.content_type.startswith("multipart/"):
            return self.json_message("Send multipart/form-data", 400)

        photo: tuple[bytes, str] | None = None
        topic = ""
        note: str | None = None
        error: web.Response | None = None
        reader = await request.multipart()
        # Read the whole body even after an error so the client can finish sending.
        while (part := await reader.next()) is not None:
            if part.name == "topic":
                topic = (await part.text()).strip()
            elif part.name == "note":
                note = (await part.text()).strip() or None
            elif part.name == "photo":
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
                    photo = (bytes(data), content_type)
        if error:
            return error
        if topic not in PHOTO_TEXT_TOPICS:
            return self.json_message(f"topic: must be one of {', '.join(PHOTO_TEXT_TOPICS)}", 400)
        if photo is None:
            return self.json_message("Field 'photo' (image) is required", 400)

        root = hass.config.media_dirs.get("local")
        if root is None:
            return self.json_message("No local media directory is configured", 500)
        day = dt_util.now().date().isoformat()
        saved = await hass.async_add_executor_job(_save, root, day, *photo)
        try:
            result = await entries[0].runtime_data.manager.async_photo_text(
                f"media-source://media_source/local/{saved}", topic, note
            )
        except HomeAssistantError as err:
            return self.json({"error": str(err)}, 500)
        return self.json(result)


class FoodIntakeLabelView(HomeAssistantView):
    """POST a nutrition label (and a photo of the prepared food), get a draft custom food back."""

    url = LABEL_URL
    name = "api:food_intake:label"
    requires_auth = True

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app[KEY_HASS]
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            return self.json_message("Food Intake is not loaded", 503)
        if not request.content_type.startswith("multipart/"):
            return self.json_message("Send multipart/form-data", 400)
        images: dict[str, tuple[bytes, str]] = {}
        error: web.Response | None = None
        reader = await request.multipart()
        while (part := await reader.next()) is not None:
            if part.name not in ("label", "prepared"):
                continue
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
                images[part.name] = (bytes(data), content_type)
        if error:
            return error
        if "label" not in images:
            return self.json_message("Field 'label' (image) is required", 400)
        root = hass.config.media_dirs.get("local")
        if root is None:
            return self.json_message("No local media directory is configured", 500)
        saved = {
            name: f"media-source://media_source/local/{await hass.async_add_executor_job(_save, root, 'foods', *image)}"
            for name, image in images.items()
        }
        try:
            draft = await entries[0].runtime_data.manager.async_read_label(saved["label"], saved.get("prepared"))
        except HomeAssistantError as err:
            return self.json({"error": str(err)}, 500)
        return self.json({"draft": draft})


class FoodIntakeExportView(HomeAssistantView):
    """GET the daily or entries CSV, built from the current data."""

    url = EXPORT_URL + "/{kind}.csv"
    name = "api:food_intake:export"
    requires_auth = True

    async def get(self, request: web.Request, kind: str) -> web.Response:
        if kind not in ("daily", "entries"):
            return self.json_message("Unknown export", 404)
        hass: HomeAssistant = request.app[KEY_HASS]
        loaded = hass.config_entries.async_loaded_entries(DOMAIN)
        if not loaded:
            return self.json_message("Food Intake is not loaded", 503)
        try:
            start = _day(request, "start")
            end = _day(request, "end")
            first, last, rows, entries = loaded[0].runtime_data.manager.export_data(start, end)
        except (ValueError, HomeAssistantError) as err:
            return self.json_message(str(err), 400)
        text = daily_csv(rows) if kind == "daily" else entries_csv(entries)
        name = f"{kind}_{first:%Y%m%d}-{last:%Y%m%d}.csv"
        return web.Response(
            body=text.encode("utf-8"),
            content_type="text/csv",
            charset="utf-8",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )


def _day(request: web.Request, key: str) -> date | None:
    value = request.query.get(key)
    return date.fromisoformat(value) if value else None
