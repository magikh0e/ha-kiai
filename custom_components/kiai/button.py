"""The button that arms anyway after a refusal."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import KiaiEntity
from .hub import Hub, KiaiConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KiaiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the button."""
    async_add_entities([ArmAnyway(entry.runtime_data)])


class ArmAnyway(KiaiEntity, ButtonEntity):
    """Arms without the sensors that were in the way. Only there after a refusal."""

    def __init__(self, hub: Hub) -> None:
        super().__init__(hub, "arm_anyway", "button.kiai_arm_anyway")

    @property
    def available(self) -> bool:
        """Return whether arming was just refused."""
        return self.hub.refusal is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return what pressing it does."""
        if not (refusal := self.hub.refusal):
            return {}
        zone = f"{refusal.zone.name}: " if self.hub.split else ""
        skipping = self.hub.skipping(refusal)
        return {
            "request": f"{zone}{refusal.mode}",
            "skipping": skipping,
            "summary": f"{zone}{refusal.mode}, without {skipping}",
        }

    async def async_press(self) -> None:
        """Arm."""
        user_id = self._context.user_id if self._context else None
        user = await self.hass.auth.async_get_user(user_id) if user_id else None
        await self.hub.async_arm_anyway(user.name if user else None, user_id)
