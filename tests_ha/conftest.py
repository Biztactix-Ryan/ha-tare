"""Tests that run the integration inside a test Home Assistant (pytest-homeassistant-custom-component)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # so `custom_components` is importable


@pytest.fixture(autouse=True)
def _integration_environment(enable_custom_integrations, enable_bluetooth):
    """Load custom integrations, and give Home Assistant a (mocked) Bluetooth stack."""
