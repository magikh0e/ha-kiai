"""Readiness, problem and hazard sensors."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .engine import Mode
from .entity import KiaiEntity
from .hub import Hub, KiaiConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KiaiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors."""
    hub = entry.runtime_data
    async_add_entities([Ready(hub), Problem(hub), Hazard(hub)])


class Ready(KiaiEntity, BinarySensorEntity):
    """On when every mode can be armed without skipping a sensor."""

    def __init__(self, hub: Hub) -> None:
        super().__init__(hub, "ready", "binary_sensor.kiai_ready_to_arm")

    @property
    def is_on(self) -> bool:
        """Return whether nothing blocks arming."""
        return not any(
            any(zone.engine.blockers(mode)) for zone in self.hub.zones for mode in Mode
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return what is in the way."""
        # Home mode has no exit delay, so it lists every open door.
        engines = [zone.engine for zone in self.hub.zones]
        ready = self.hub.ready_modes()
        blocked = [mode for mode in Mode if mode not in ready]
        if not blocked:
            summary = "Every mode"
        elif len(blocked) == 1:
            summary = f"All but {blocked[0]}"
        else:
            summary = ", ".join(ready).capitalize() or "No mode"
        return {
            "modes": ready,
            "summary": summary,
            "open": [e for engine in engines for e in engine.blockers(Mode.HOME)[0]],
            "offline": [e for engine in engines for e in engine.blockers(Mode.AWAY)[1]],
        }


class Problem(KiaiEntity, BinarySensorEntity):
    """On when a security device is offline or low on battery."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, hub: Hub) -> None:
        super().__init__(hub, "problem", "binary_sensor.kiai_problem")

    @property
    def is_on(self) -> bool:
        """Return whether anything needs attention."""
        return bool(self.hub.offline or self.hub.low_battery)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the devices with problems."""
        return {
            "offline": sorted(self.hub.offline),
            "low_battery": self.hub.low_battery,
        }


class Hazard(KiaiEntity, BinarySensorEntity):
    """On while any leak, smoke or gas sensor is active."""

    _attr_device_class = BinarySensorDeviceClass.SAFETY

    def __init__(self, hub: Hub) -> None:
        super().__init__(hub, "hazard", "binary_sensor.kiai_hazard")

    @property
    def is_on(self) -> bool:
        """Return whether a hazard is present."""
        return bool(self.hub.hazards)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the active sensors."""
        return {"active": self.hub.hazards}
