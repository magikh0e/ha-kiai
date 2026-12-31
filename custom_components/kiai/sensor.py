"""The activity log and the countdown."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .entity import KiaiEntity
from .hub import Hub, KiaiConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KiaiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors."""
    hub = entry.runtime_data
    async_add_entities([LastEvent(hub), Countdown(hub)])


class LastEvent(KiaiEntity, SensorEntity):
    """The latest thing the alarm noticed, with recent history."""

    _unrecorded_attributes = frozenset({"history"})

    def __init__(self, hub: Hub) -> None:
        super().__init__(hub, "last_event", "sensor.kiai_last_event")

    @property
    def native_value(self) -> str:
        """Return the latest message."""
        # Never unknown: the dashboard's buttons would lose their color.
        return self.hub.log[0]["message"][:255] if self.hub.log else "Nothing yet"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return recent history."""
        return {"history": self.hub.log[:20]}


class Countdown(KiaiEntity, SensorEntity):
    """When the exit or entry delay runs out."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, hub: Hub) -> None:
        super().__init__(hub, "countdown", "sensor.kiai_countdown")

    @property
    def native_value(self) -> datetime | None:
        """Return the end of the delay that matters most, if one is running."""
        end = self.hub.countdown
        return dt_util.utc_from_timestamp(end) if end else None
