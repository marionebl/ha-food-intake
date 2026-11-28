"""Fixtures for Kalorien tests."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations: None) -> None:
    """Allow loading custom_components."""
