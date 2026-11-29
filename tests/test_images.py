"""Tests for the downscaling of uploaded photos."""

from __future__ import annotations

import io
import logging
from pathlib import Path

import aiohttp
from PIL import Image, ImageOps
import pytest

from custom_components.food_intake.images import MAX_EDGE, downscale

from .test_pending import ANSWER, URL
from .conftest import FakeAI

GPS_IFD = 0x8825


def jpeg(size: tuple[int, int], *, orientation: int | None = None, gps: bool = False) -> bytes:
    image = Image.effect_noise(size, 60).convert("RGB")
    out = io.BytesIO()
    if not orientation and not gps:
        image.save(out, "JPEG", quality=95)  # no EXIF block at all
        return out.getvalue()
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    if gps:
        ifd = exif.get_ifd(GPS_IFD)
        ifd[1], ifd[2], ifd[3], ifd[4] = "N", (53.0, 33.0, 0.0), "E", (10.0, 0.0, 0.0)
    image.save(out, "JPEG", quality=95, exif=exif)
    return out.getvalue()


def open_image(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


def test_a_large_photo_is_scaled_to_1280_and_loses_its_metadata() -> None:
    source = jpeg((4000, 3000), gps=True)
    assert open_image(source).getexif().get_ifd(GPS_IFD)  # the test image does carry a location

    result = downscale(source)

    assert result is not None
    image = open_image(result)
    assert (MAX_EDGE, image.format, image.size) == (1280, "JPEG", (1280, 960))
    assert len(image.getexif()) == 0 and "exif" not in image.info
    assert len(result) < len(source)


def test_orientation_is_applied_before_scaling() -> None:
    source = jpeg((400, 300), orientation=6)  # pixels are landscape, the display is portrait
    assert ImageOps.exif_transpose(open_image(source)).size == (300, 400)

    image = open_image(downscale(source) or b"")

    assert image.size == (300, 400)
    assert len(image.getexif()) == 0


def test_a_tall_photo_is_limited_on_its_longest_edge() -> None:
    assert open_image(downscale(jpeg((1500, 3000))) or b"").size == (640, 1280)


def test_small_photos_are_not_upscaled() -> None:
    assert open_image(downscale(jpeg((800, 600))) or b"").size == (800, 600)


def test_png_with_alpha_becomes_an_rgb_jpeg() -> None:
    out = io.BytesIO()
    Image.new("RGBA", (200, 100), (255, 0, 0, 128)).save(out, "PNG")
    image = open_image(downscale(out.getvalue()) or b"")
    assert (image.format, image.mode, image.size) == ("JPEG", "RGB", (200, 100))


def test_a_small_jpeg_without_exif_is_kept_byte_identical() -> None:
    source = jpeg((1024, 768))
    assert b"Exif" not in source[:200]
    assert downscale(source) == source


def test_the_same_image_with_gps_is_reencoded_without_exif() -> None:
    source = jpeg((1024, 768), gps=True)
    result = downscale(source)
    assert result is not None and result != source
    image = open_image(result)
    assert image.size == (1024, 768) and len(image.getexif()) == 0


def test_a_png_of_1024_by_768_becomes_a_jpeg() -> None:
    out = io.BytesIO()
    Image.new("RGB", (1024, 768), (10, 200, 30)).save(out, "PNG")
    result = downscale(out.getvalue())
    assert result is not None and result[:3] == b"\xff\xd8\xff"
    assert open_image(result).format == "JPEG"


def test_a_2000_px_jpeg_without_exif_is_downscaled() -> None:
    source = jpeg((2000, 1500))
    result = downscale(source)
    assert result is not None and result != source
    assert open_image(result).size == (1280, 960)


def test_unreadable_data_gives_none() -> None:
    assert downscale(b"not an image at all") is None


async def test_the_endpoint_saves_the_downscaled_jpeg(setup, hass_client, ai: FakeAI, media_dir: Path) -> None:
    ai.queue(dict(ANSWER))
    data = aiohttp.FormData()
    data.add_field("photo", jpeg((4000, 3000), gps=True), filename="p.jpg", content_type="image/jpeg")
    resp = await (await hass_client()).post(URL, data=data)

    assert resp.status == 200
    saved = list((media_dir / "food_intake").rglob("*.jpg"))
    assert len(saved) == 1
    image = Image.open(saved[0])
    assert image.size == (1280, 960) and len(image.getexif()) == 0
    body = await resp.json()
    assert body["pending"]["photos"][0].endswith(saved[0].name)
    assert ai.tasks[0].attachments[0].media_content_id == body["pending"]["photos"][0]


async def test_an_unreadable_photo_is_saved_unchanged_with_one_warning(
    setup, hass_client, ai: FakeAI, media_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    ai.queue(dict(ANSWER))
    original = b"\x00random bytes" * 100
    data = aiohttp.FormData()
    data.add_field("photo", original, filename="p.heic", content_type="image/heic")
    with caplog.at_level(logging.WARNING, logger="custom_components.food_intake"):
        resp = await (await hass_client()).post(URL, data=data)

    assert resp.status == 200
    saved = list((media_dir / "food_intake").rglob("*.heic"))
    assert len(saved) == 1 and saved[0].read_bytes() == original
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and r.name.startswith("custom_components.food_intake")]
    assert len(warnings) == 1
