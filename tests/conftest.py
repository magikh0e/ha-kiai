"""Shared fixtures."""

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_mock_service


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations):
    """Let Home Assistant load the integration from this repository."""


@pytest.fixture
def calls(hass: HomeAssistant):
    """Record every call the alarm makes to other devices."""
    services = {
        "notify": ["mobile_app_phone"],
        "siren": ["turn_on", "turn_off"],
        "light": ["turn_on", "turn_off"],
        "tts": ["speak"],
        "media_player": ["volume_set"],
        "switch": ["turn_on", "turn_off"],
        "scene": ["apply", "create", "turn_on"],
    }
    return {
        f"{domain}.{name}": async_mock_service(hass, domain, name)
        for domain, names in services.items()
        for name in names
    }
