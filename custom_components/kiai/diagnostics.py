"""Diagnostics download."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_CODES, CONF_NOTIFY, CONF_PERSONS
from .hub import KiaiConfigEntry

REDACT = {CONF_CODES, CONF_NOTIFY, CONF_PERSONS, "changed_by"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: KiaiConfigEntry
) -> dict[str, Any]:
    """Return settings and state without codes or people."""
    hub = entry.runtime_data
    return {
        "options": async_redact_data(hub.options, REDACT),
        "zones": {
            zone.id: {
                "engine": async_redact_data(zone.engine.dump(), REDACT),
                "sensors": {e: s.value for e, s in zone.engine.status.items()},
            }
            for zone in hub.zones
        },
        "test_mode": hub.test_mode,
        "offline": sorted(hub.offline),
        "low_battery": hub.low_battery,
    }
