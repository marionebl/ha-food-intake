"""Tests for the CSV export: the HTTP view and the export_csv service."""

from __future__ import annotations

import csv
import io
from typing import Any

import pytest

from homeassistant.core import HomeAssistant

from .conftest import call, local
from .test_days_log import DAY_FIELDS, ENTRY_FIELDS, _day_28, _log, rollover

pytestmark = pytest.mark.usefixtures("setup")

URL = "/api/food_intake/export"


def parse(text: str) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(text, newline=""))
    return list(reader.fieldnames or []), list(reader)


async def fetch(client, kind: str, **params: str) -> tuple[list[str], list[dict[str, str]]]:
    resp = await client.get(f"{URL}/{kind}.csv", params=params)
    assert resp.status == 200
    return parse(await resp.text())


async def test_authentication_is_required(hass_client_no_auth) -> None:
    client = await hass_client_no_auth()
    resp = await client.get(f"{URL}/entries.csv")
    assert resp.status == 401


async def test_entries_csv_has_the_headers_and_download_name(hass: HomeAssistant, hass_client) -> None:
    await _log(hass, "a", 500, "green", when="2026-11-27T12:00:00")
    client = await hass_client()

    resp = await client.get(f"{URL}/entries.csv", params={"start": "2026-11-27", "end": "2026-11-27"})

    assert resp.status == 200
    assert resp.headers["Content-Type"] == "text/csv; charset=utf-8"
    assert resp.headers["Content-Disposition"] == 'attachment; filename="entries_20261127-20261127.csv"'
    text = await resp.text()
    header_line = text.splitlines()[0]
    assert "ts" in header_line.split(",") and "cum_kcal_day" in header_line.split(",")
    assert parse(text)[0] == ENTRY_FIELDS


async def test_daily_and_entries_content(hass: HomeAssistant, hass_client, freezer, weights: list) -> None:
    weights.append((local(2026, 11, 28, 7), 79.5))
    client = await hass_client()
    await _day_28(hass)
    await rollover(hass, freezer)
    freezer.move_to(local(2026, 11, 28, 12))  # the client's access token expires otherwise

    header, rows = await fetch(client, "daily", start="2026-11-28", end="2026-11-28")
    assert header == DAY_FIELDS
    assert rows == [{
        "date": "2026-11-28", "eaten": "1000", "green": "400", "yellow": "0", "orange": "600",
        "entries_count": "2", "water_ml": "0", "budget": "1900", "base_budget": "1900", "activity_bonus": "0",
        "active_energy": "0", "range_low": "1650", "range_high": "2000", "range_position": "below",
        "tdee": "", "tdee_source": "start", "trend_weight": "79.5", "weight": "79.5",
        "logged": "true", "fast": "false", "sick": "false",
    }]
    resp = await client.get(f"{URL}/daily.csv", params={"start": "2026-11-28", "end": "2026-11-28"})
    assert 'filename="daily_20261128-20261128.csv"' in resp.headers["Content-Disposition"]

    header, rows = await fetch(client, "entries", start="2026-11-28", end="2026-11-28")
    assert [(r["date"], r["time"], r["food"], r["kcal"], r["cum_kcal_day"], r["color"]) for r in rows] == [
        ("2026-11-28", "08:00:00", "salad", "400", "400", "green"),
        ("2026-11-28", "12:30:00", "fries", "600", "1000", "orange"),
    ]
    assert rows[0]["amount"] == "1.0" and rows[0]["unit"] == "portion" and rows[0]["source"] == "manual"
    assert rows[0]["confidence"] == rows[0]["code"] == rows[0]["source_db"] == rows[0]["note"] == ""


async def test_defaults_cover_all_finished_days(hass: HomeAssistant, setup, hass_client) -> None:
    await _log(hass, "a", 500, "green", when="2026-11-20T12:00:00")
    await _log(hass, "b", 500, "green", when="2026-11-26T12:00:00")
    await _log(hass, "today", 500, "green")
    await setup.runtime_data.manager.async_backfill()
    client = await hass_client()

    resp = await client.get(f"{URL}/daily.csv")
    assert 'filename="daily_20261120-20261127.csv"' in resp.headers["Content-Disposition"]
    _, rows = parse(await resp.text())
    assert len(rows) == 8 and rows[0]["date"] == "2026-11-20" and rows[-1]["date"] == "2026-11-27"
    assert rows[0]["budget"] == ""

    _, entries = await fetch(client, "entries")
    assert [e["food"] for e in entries] == ["a", "b"]


async def test_range_limits_rows_and_entries(hass: HomeAssistant, setup, hass_client) -> None:
    await _log(hass, "a", 500, "green", when="2026-11-20T12:00:00")
    await _log(hass, "b", 500, "green", when="2026-11-24T12:00:00")
    await setup.runtime_data.manager.async_backfill()
    client = await hass_client()

    _, rows = await fetch(client, "daily", start="2026-11-23", end="2026-11-25")
    _, entries = await fetch(client, "entries", start="2026-11-23", end="2026-11-25")

    assert [r["date"] for r in rows] == ["2026-11-23", "2026-11-24", "2026-11-25"]
    assert [e["food"] for e in entries] == ["b"]


async def test_unicode_and_quoting_survive(hass: HomeAssistant, setup, hass_client) -> None:
    await _log(hass, "Müsli, mit Obst", 300, "green", when="2026-11-27T08:00:00", note='he said "ok"')
    await setup.runtime_data.manager.async_backfill()
    client = await hass_client()
    _, entries = await fetch(client, "entries", start="2026-11-27", end="2026-11-27")
    assert entries[0]["food"] == "Müsli, mit Obst" and entries[0]["note"] == 'he said "ok"'


async def test_every_request_reflects_the_current_data(hass: HomeAssistant, setup, hass_client) -> None:
    await _log(hass, "a", 500, "green", when="2026-11-27T12:00:00")
    await setup.runtime_data.manager.async_backfill()
    client = await hass_client()
    params = {"start": "2026-11-27", "end": "2026-11-27"}
    assert [r["eaten"] for r in (await fetch(client, "daily", **params))[1]] == ["500"]
    await _log(hass, "b", 100, "green", when="2026-11-27T13:00:00")
    assert [r["eaten"] for r in (await fetch(client, "daily", **params))[1]] == ["600"]


async def test_unknown_kind_is_not_found(hass_client) -> None:
    client = await hass_client()
    assert (await client.get(f"{URL}/weights.csv")).status == 404


@pytest.mark.parametrize(
    "params",
    [{"start": "2026-11-28", "end": "2026-11-01"}, {"start": "yesterday"}, {"end": "2026-13-01"}],
)
async def test_bad_dates_are_a_bad_request(hass_client, params: dict[str, str]) -> None:
    client = await hass_client()
    resp = await client.get(f"{URL}/entries.csv", params=params)
    assert resp.status == 400
    assert "message" in await resp.json()


async def test_not_loaded_returns_503(hass: HomeAssistant, hass_client, setup) -> None:
    await hass.config_entries.async_unload(setup.entry_id)
    client = await hass_client()
    assert (await client.get(f"{URL}/entries.csv")).status == 503


async def test_service_returns_signed_urls_that_work_without_auth(
    hass: HomeAssistant, hass_client_no_auth, setup, freezer
) -> None:
    await _day_28(hass)
    await rollover(hass, freezer)

    resp: dict[str, Any] = await call(hass, "export_csv", start="2026-11-28", end="2026-11-28")

    assert set(resp) == {"daily_url", "entries_url", "rows", "entries"}
    assert (resp["rows"], resp["entries"]) == (1, 2)
    for kind in ("daily", "entries"):
        url = resp[f"{kind}_url"]
        assert url.startswith(f"{URL}/{kind}.csv?")
        assert "authSig=" in url and "start=2026-11-28" in url and "end=2026-11-28" in url
    client = await hass_client_no_auth()
    daily = await client.get(resp["daily_url"])
    assert daily.status == 200
    assert parse(await daily.text())[0] == DAY_FIELDS
    entries = await client.get(resp["entries_url"])
    assert entries.status == 200
    assert [r["food"] for r in parse(await entries.text())[1]] == ["salad", "fries"]


async def test_signed_url_is_good_for_24_hours(hass: HomeAssistant, hass_client_no_auth, setup, freezer) -> None:
    await _day_28(hass)
    resp = await call(hass, "export_csv", start="2026-11-28", end="2026-11-28")
    client = await hass_client_no_auth()
    assert (await client.get(resp["entries_url"])).status == 200
    assert (await client.get(resp["entries_url"].replace("2026-11-28", "2026-11-27"))).status == 401


async def test_service_defaults_to_all_finished_days(hass: HomeAssistant, setup) -> None:
    await _log(hass, "a", 500, "green", when="2026-11-20T12:00:00")
    await setup.runtime_data.manager.async_backfill()
    resp = await call(hass, "export_csv")
    assert resp["rows"] == 8
    assert "start=2026-11-20" in resp["daily_url"] and "end=2026-11-27" in resp["daily_url"]


async def test_service_needs_no_media_directory(hass: HomeAssistant) -> None:
    hass.config.media_dirs = {}
    resp = await call(hass, "export_csv")
    assert resp["rows"] == 0 and resp["daily_url"]
