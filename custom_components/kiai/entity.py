"""Shared entity base."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, NAME
from .hub import Hub


class KiaiEntity(Entity):
    """An entity that redraws whenever the hub reports a change."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, hub: Hub, key: str, entity_id: str) -> None:
        self.hub = hub
        # Built from the name, the ʻokina would turn this into "kia_i".
        self.entity_id = entity_id
        self._attr_unique_id = f"{hub.entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, hub.entry.entry_id)},
            name=NAME,
            manufacturer=NAME,
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        """Follow the hub."""
        self.async_on_remove(self.hub.async_listen(self.async_write_ha_state))
