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
from .entity import PerimeterEntity
from .hub import Hub, PerimeterConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PerimeterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors."""
    hub = entry.runtime_data
    async_add_entities([Ready(hub), Problem(hub), Hazard(hub)])


class Ready(PerimeterEntity, BinarySensorEntity):
    """On when every mode can be armed without skipping a sensor."""

    def __init__(self, hub: Hub) -> None:
        super().__init__(hub, "ready")

    @property
    def is_on(self) -> bool:
        """Return whether nothing blocks arming."""
        return not any(any(self.hub.engine.blockers(mode)) for mode in Mode)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return what is in the way."""
        # Home mode has no exit delay, so it lists every open door.
        open_, _ = self.hub.engine.blockers(Mode.HOME)
        _, offline = self.hub.engine.blockers(Mode.AWAY)
        return {"open": list(open_), "offline": list(offline)}


class Problem(PerimeterEntity, BinarySensorEntity):
    """On when a security device is offline or low on battery."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, hub: Hub) -> None:
        super().__init__(hub, "problem")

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


class Hazard(PerimeterEntity, BinarySensorEntity):
    """On while any leak, smoke or gas sensor is active."""

    _attr_device_class = BinarySensorDeviceClass.SAFETY

    def __init__(self, hub: Hub) -> None:
        super().__init__(hub, "hazard")

    @property
    def is_on(self) -> bool:
        """Return whether a hazard is present."""
        return bool(self.hub.engine.hazards)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the active sensors."""
        return {"active": list(self.hub.engine.hazards)}
