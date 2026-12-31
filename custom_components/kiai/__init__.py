"""Kiaʻi: a self-hosted security system for Home Assistant."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .alarm_control_panel import zone_of_panel
from .const import DOMAIN
from .engine import Mode
from .evidence import EvidenceView
from .hub import Hub, KiaiConfigEntry

PLATFORMS = [
    Platform.ALARM_CONTROL_PANEL,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.SENSOR,
    Platform.SWITCH,
]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

ARM_SCHEMA = vol.Schema(
    {
        vol.Required("mode"): vol.Coerce(Mode),
        vol.Optional("code"): cv.string,
        vol.Optional("force", default=False): cv.boolean,
        vol.Optional("panel"): cv.entity_id,
    }
)
TEST_MODE_SCHEMA = vol.Schema(
    {vol.Required("enabled"): cv.boolean, vol.Optional("code"): cv.string}
)
TEST_SCHEMA = vol.Schema(
    {vol.Required("output"): vol.In(["phones", "voice", "lights", "siren"])}
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions and the snapshot endpoint."""
    hass.http.register_view(EvidenceView())

    def hub() -> Hub:
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="not_loaded"
            )
        return entries[0].runtime_data

    async def who(call: ServiceCall) -> str | None:
        if not call.context.user_id:
            return None
        user = await hass.auth.async_get_user(call.context.user_id)
        return user.name if user else None

    async def check(call: ServiceCall, entity_id: str) -> None:
        """Hold these actions to what the user may do with the entity itself."""
        if not call.context.user_id:
            return
        user = await hass.auth.async_get_user(call.context.user_id)
        if not user or not user.permissions.check_entity(entity_id, POLICY_CONTROL):
            raise Unauthorized(context=call.context, entity_id=entity_id)

    async def arm(call: ServiceCall) -> None:
        kiai, zone = hub(), None
        await check(call, call.data.get("panel") or "alarm_control_panel.kiai")
        if (panel := call.data.get("panel")) and not (
            zone := zone_of_panel(hass, kiai, panel)
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="not_a_panel"
            )
        await kiai.async_arm(
            call.data["mode"],
            call.data.get("code"),
            force=call.data["force"],
            by=await who(call),
            zone=zone,
            source=call.context.user_id,
        )

    async def test_output(call: ServiceCall) -> None:
        if call.context.user_id:
            user = await hass.auth.async_get_user(call.context.user_id)
            if not user or not user.is_admin:
                raise Unauthorized(context=call.context)
        await hub().responder.async_test(call.data["output"])

    async def set_test_mode(call: ServiceCall) -> None:
        await check(call, "switch.kiai_test_mode")
        await hub().async_change_test_mode(
            call.data["enabled"], call.data.get("code"), call.context.user_id
        )

    hass.services.async_register(
        DOMAIN, "set_test_mode", set_test_mode, TEST_MODE_SCHEMA
    )
    hass.services.async_register(DOMAIN, "arm", arm, ARM_SCHEMA)
    hass.services.async_register(DOMAIN, "test_output", test_output, TEST_SCHEMA)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: KiaiConfigEntry) -> bool:
    """Start the alarm."""
    hub = Hub(hass, entry)
    await hub.async_start()
    entry.runtime_data = hub
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: KiaiConfigEntry) -> bool:
    """Stop the alarm. Its state is saved and picked up on the next start."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_stop()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: KiaiConfigEntry) -> None:
    """Delete the saved state. Snapshots are left for the owner to remove."""
    await Hub(hass, entry).async_forget()
