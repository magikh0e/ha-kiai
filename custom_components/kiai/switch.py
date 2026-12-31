"""The test mode switch."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import KiaiEntity
from .hub import Hub, KiaiConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KiaiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the switch."""
    async_add_entities([TestMode(entry.runtime_data)])


class TestMode(KiaiEntity, SwitchEntity):
    """While on, the alarm only reports what it would have done."""

    __test__ = False
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, hub: Hub) -> None:
        super().__init__(hub, "test_mode", "switch.kiai_test_mode")

    @property
    def is_on(self) -> bool:
        """Return whether test mode is on."""
        return self.hub.test_mode

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enter test mode. Refused if there are PINs: a switch cannot ask for one."""
        await self.hub.async_change_test_mode(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Go live."""
        await self.hub.async_change_test_mode(False)
