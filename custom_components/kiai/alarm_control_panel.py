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
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import CONF_CODE_TO_ARM, CONF_CODES, DOMAIN
from .engine import Mode, State
from .entity import KiaiEntity
from .hub import Hub, KiaiConfigEntry, Zone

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
    """Add a panel for the house and one for each zone."""
    hub = entry.runtime_data
    panels = [Panel(hub, zone) for zone in hub.zones]
    # Clear away the panels of zones that were removed.
    registry = er.async_get(hass)
    current = {panel.unique_id for panel in panels}
    for old in er.async_entries_for_config_entry(registry, entry.entry_id):
        if old.domain == "alarm_control_panel" and old.unique_id not in current:
            registry.async_remove(old.entity_id)
    async_add_entities(panels)


def zone_of_panel(hass: HomeAssistant, hub: Hub, entity_id: str) -> Zone | None:
    """Return the zone a panel controls."""
    entity = er.async_get(hass).async_get(entity_id)
    if entity is None or entity.platform != DOMAIN:
        return None
    return next(
        (z for z in hub.zones if entity.unique_id == Panel(hub, z).unique_id), None
    )


class Panel(KiaiEntity, AlarmControlPanelEntity):
    """The arm and disarm control."""

    _attr_supported_features = (
        Feature.ARM_HOME
        | Feature.ARM_NIGHT
        | Feature.ARM_AWAY
        | Feature.ARM_VACATION
        | Feature.TRIGGER
    )

    def __init__(self, hub: Hub, zone: Zone) -> None:
        if zone.is_main:
            super().__init__(hub, "panel", "alarm_control_panel.kiai")
        else:
            super().__init__(
                hub, f"zone_{zone.id}", f"alarm_control_panel.kiai_{zone.id}"
            )
        self.zone = zone
        self._attr_name = None if zone.is_main else zone.name
        has_codes = bool(hub.options[CONF_CODES])
        self._attr_code_format = CodeFormat.NUMBER if has_codes else None
        self._attr_code_arm_required = has_codes and hub.options[CONF_CODE_TO_ARM]

    @property
    def alarm_state(self) -> PanelState:
        """Return the state shown on the panel."""
        engine = self.zone.engine
        if engine.state is State.ARMED and engine.mode:
            return ARMED[engine.mode]
        return PanelState(engine.state.value)

    @property
    def changed_by(self) -> str | None:
        """Return who last changed the alarm."""
        return self.zone.engine.changed_by

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return details for dashboards and automations."""
        engine = self.zone.engine
        waiting = engine.deadline and engine.state in (State.ARMING, State.PENDING)
        return {
            # When the exit or entry delay runs out.
            "until": dt_util.utc_from_timestamp(engine.deadline) if waiting else None,
            "mode": engine.mode,
            "triggered_by": engine.triggered_by,
            "not_protected": list(engine.bypassed),
            "test_mode": self.hub.test_mode,
            "zone": self.zone.name if self.hub.split else None,
        }

    @property
    def _source(self) -> str | None:
        return self._context.user_id if self._context else None

    async def _who(self) -> str | None:
        user_id = self._source
        user = await self.hass.auth.async_get_user(user_id) if user_id else None
        return user.name if user else None

    async def async_alarm_disarm(self, code: str | None = None) -> None:
        """Disarm."""
        await self.hub.async_disarm(code, await self._who(), self.zone, self._source)

    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        """Arm with people inside."""
        await self.hub.async_arm(
            Mode.HOME, code, by=await self._who(), zone=self.zone, source=self._source
        )

    async def async_alarm_arm_night(self, code: str | None = None) -> None:
        """Arm for the night."""
        await self.hub.async_arm(
            Mode.NIGHT, code, by=await self._who(), zone=self.zone, source=self._source
        )

    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        """Arm an empty house."""
        await self.hub.async_arm(
            Mode.AWAY, code, by=await self._who(), zone=self.zone, source=self._source
        )

    async def async_alarm_arm_vacation(self, code: str | None = None) -> None:
        """Arm for a longer absence."""
        await self.hub.async_arm(
            Mode.VACATION,
            code,
            by=await self._who(),
            zone=self.zone,
            source=self._source,
        )

    async def async_alarm_trigger(self, code: str | None = None) -> None:
        """Panic button. Never asks for a code."""
        self.hub.async_panic(await self._who(), self.zone)
