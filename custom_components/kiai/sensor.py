"""The activity log sensor."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import KiaiEntity
from .hub import Hub, KiaiConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KiaiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensor."""
    async_add_entities([LastEvent(entry.runtime_data)])


class LastEvent(KiaiEntity, SensorEntity):
    """The latest thing the alarm noticed, with recent history."""

    _unrecorded_attributes = frozenset({"history"})

    def __init__(self, hub: Hub) -> None:
        super().__init__(hub, "last_event", "sensor.kiai_last_event")

    @property
    def native_value(self) -> str | None:
        """Return the latest message."""
        return self.hub.log[0]["message"][:255] if self.hub.log else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return recent history."""
        return {"history": self.hub.log[:20]}
