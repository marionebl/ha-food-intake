"""Downscaling of uploaded photos."""

from __future__ import annotations

import io
import logging

from PIL import Image, ImageOps

_LOGGER = logging.getLogger(__name__)

MAX_EDGE = 1280
JPEG_QUALITY = 80
JPEG_MAGIC = b"\xff\xd8\xff"


def downscale(data: bytes) -> bytes | None:
    """JPEG without metadata, longest edge at most MAX_EDGE; None if it is not a readable image.

    A small JPEG without an EXIF block is returned as it is.
    """
    try:
        with Image.open(io.BytesIO(data)) as source:
            # Header only: a small JPEG without EXIF needs no re-encoding.
            if data[:3] == JPEG_MAGIC and "exif" not in source.info and max(source.size) <= MAX_EDGE:
                return data
            image = ImageOps.exif_transpose(source)
            image.thumbnail((MAX_EDGE, MAX_EDGE))  # keeps the aspect ratio, never upscales
            out = io.BytesIO()
            image.convert("RGB").save(out, "JPEG", quality=JPEG_QUALITY, optimize=True)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        _LOGGER.warning("Could not read the photo as an image; saving the original")
        return None
    return out.getvalue()
