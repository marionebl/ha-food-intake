"""Checks of the files HACS and Home Assistant read."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parent.parent
COMPONENT = ROOT / "custom_components" / "food_intake"
SERVICES = {"log", "log_photo", "confirm_pending", "set_container", "suggest_snack", "suggest_meal", "list_corrections", "forget_correction", "query", "food_report", "merge_foods", "rename_food", "set_vessel", "add_vessel", "merge_vessels", "list_vessels", "update_entry", "delete_entry", "status", "list_entries", "search_food", "recipe_nutrition", "protein_plan", "off_draft", "list_foods", "save_food", "update_food", "delete_food", "set_day_logged", "set_day_sick", "daily_summary", "export_csv", "health_pending", "health_mark_synced", "log_weight", "macros", "list_meals", "save_meal", "delete_meal", "log_meal", "rename_meal"}


@pytest.fixture(scope="module")
def manifest() -> dict:
    return json.loads((COMPONENT / "manifest.json").read_text())


def test_manifest_has_the_keys_hacs_requires(manifest: dict) -> None:
    for key in ("domain", "name", "codeowners", "documentation", "issue_tracker", "version"):
        assert manifest[key], key
    assert manifest["domain"] == COMPONENT.name == "food_intake"
    assert manifest["codeowners"] == ["@marionebl"]
    assert manifest["documentation"] == "https://github.com/marionebl/ha-food-intake"
    assert manifest["issue_tracker"] == "https://github.com/marionebl/ha-food-intake/issues"
    assert manifest["name"] == "Food Intake"
    assert manifest["version"] == "0.1.0"


def test_manifest_matches_the_brief(manifest: dict) -> None:
    assert manifest["config_flow"] is True
    assert manifest["integration_type"] == "service"
    assert manifest["iot_class"] == "local_polling"
    assert manifest["requirements"] == []
    assert set(manifest["dependencies"]) == {"http", "recorder", "ai_task", "media_source"}


def test_hacs_json() -> None:
    hacs = json.loads((ROOT / "hacs.json").read_text())
    assert hacs["name"] == "Food Intake"
    assert (ROOT / "README.md").exists()


def test_services_are_described_everywhere() -> None:
    yaml_services = set(yaml.safe_load((COMPONENT / "services.yaml").read_text()))
    strings = json.loads((COMPONENT / "strings.json").read_text())
    english = json.loads((COMPONENT / "translations" / "en.json").read_text())
    assert yaml_services == SERVICES
    assert set(strings["services"]) == SERVICES
    assert set(english["services"]) == SERVICES


def test_translation_has_the_same_keys_as_strings() -> None:
    def keys(node, prefix=""):
        if isinstance(node, dict):
            return {k for name, child in node.items() for k in keys(child, f"{prefix}/{name}")}
        return {prefix}

    strings = json.loads((COMPONENT / "strings.json").read_text())
    english = json.loads((COMPONENT / "translations" / "en.json").read_text())
    assert keys(strings) == keys(english)


def test_the_source_options_of_log_and_log_photo_match_the_schema() -> None:
    from custom_components.food_intake.const import SOURCES

    services = yaml.safe_load((Path(__file__).parent.parent / "custom_components" / "food_intake" / "services.yaml").read_text())
    for name in ("log", "log_photo"):
        assert services[name]["fields"]["source"]["selector"]["select"]["options"] == list(SOURCES)
    assert "dashboard" in SOURCES
