"""The alarm panel."""

from __future__ import annotations

from typing import Any

from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
    CodeFormat,
)
from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntityFeature as Feature,
)
from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelState as PanelState,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_CODE_TO_ARM, CONF_CODES
from .engine import Mode, State
from .entity import KiaiEntity
from .hub import Hub, KiaiConfigEntry

ARMED = {
    Mode.HOME: PanelState.ARMED_HOME,
    Mode.NIGHT: PanelState.ARMED_NIGHT,
    Mode.AWAY: PanelState.ARMED_AWAY,
    Mode.VACATION: PanelState.ARMED_VACATION,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KiaiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the panel."""
    async_add_entities([Panel(entry.runtime_data)])


class Panel(KiaiEntity, AlarmControlPanelEntity):
    """The arm and disarm control."""

    _attr_name = None
    _attr_supported_features = (
        Feature.ARM_HOME
        | Feature.ARM_NIGHT
        | Feature.ARM_AWAY
        | Feature.ARM_VACATION
        | Feature.TRIGGER
    )

    def __init__(self, hub: Hub) -> None:
        super().__init__(hub, "panel", "alarm_control_panel.kiai")
        has_codes = bool(hub.options[CONF_CODES])
        self._attr_code_format = CodeFormat.NUMBER if has_codes else None
        self._attr_code_arm_required = has_codes and hub.options[CONF_CODE_TO_ARM]

    @property
    def alarm_state(self) -> PanelState:
        """Return the state shown on the panel."""
        engine = self.hub.engine
        if engine.state is State.ARMED and engine.mode:
            return ARMED[engine.mode]
        return PanelState(engine.state.value)

    @property
    def changed_by(self) -> str | None:
        """Return who last changed the alarm."""
        return self.hub.engine.changed_by

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return details for dashboards and automations."""
        engine = self.hub.engine
        return {
            "mode": engine.mode,
            "triggered_by": engine.triggered_by,
            "not_protected": list(engine.bypassed),
            "test_mode": self.hub.test_mode,
        }

    async def _who(self) -> str | None:
        user_id = self._context.user_id if self._context else None
        user = await self.hass.auth.async_get_user(user_id) if user_id else None
        return user.name if user else None

    async def async_alarm_disarm(self, code: str | None = None) -> None:
        """Disarm."""
        await self.hub.async_disarm(code, await self._who())

    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        """Arm with people inside."""
        await self.hub.async_arm(Mode.HOME, code, by=await self._who())

    async def async_alarm_arm_night(self, code: str | None = None) -> None:
        """Arm for the night."""
        await self.hub.async_arm(Mode.NIGHT, code, by=await self._who())

    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        """Arm an empty house."""
        await self.hub.async_arm(Mode.AWAY, code, by=await self._who())

    async def async_alarm_arm_vacation(self, code: str | None = None) -> None:
        """Arm for a longer absence."""
        await self.hub.async_arm(Mode.VACATION, code, by=await self._who())

    async def async_alarm_trigger(self, code: str | None = None) -> None:
        """Panic button. Never asks for a code."""
        self.hub.async_panic(await self._who())
