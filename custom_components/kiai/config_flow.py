"""Setup and options screens."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector as sel

from . import const as c
from .codes import make_code, match_code
from .engine import Role

HAZARD_CLASSES = {"moisture", "smoke", "gas", "carbon_monoxide"}
MOTION_CLASSES = {"motion", "occupancy", "presence", "moving"}
DOOR_CLASSES = {"door", "garage_door"}
SHELL_CLASSES = {"window", "opening"}
MIN_PIN = 4


def _entities(*domains: str, multiple: bool = True) -> sel.EntitySelector:
    return sel.EntitySelector(
        sel.EntitySelectorConfig(
            domain=list(domains), multiple=multiple, exclude_entities=[c.LIVE_VIEW]
        )
    )


def _number(low: int, high: int, unit: str) -> vol.All:
    return vol.All(
        sel.NumberSelector(
            sel.NumberSelectorConfig(
                min=low,
                max=high,
                unit_of_measurement=unit,
                mode=sel.NumberSelectorMode.BOX,
            )
        ),
        vol.Coerce(int),
    )


def _choice(key: str, *options: str) -> sel.SelectSelector:
    return sel.SelectSelector(
        sel.SelectSelectorConfig(options=list(options), translation_key=key)
    )


def suggest_sensors(hass: HomeAssistant) -> dict[str, list[str]]:
    """Guess each sensor's role from its device class."""
    registry = er.async_get(hass)
    found: dict[str, list[str]] = {key: [] for key in c.CONF_ROLES.values()}
    vehicles = {
        entity.device_id
        for entity in registry.entities.values()
        if entity.domain == "device_tracker" and entity.device_id
    }
    moving: set[str] = set()
    for state in hass.states.async_all("binary_sensor"):
        if state.state == "unavailable":
            continue
        kind = state.attributes.get("device_class")
        entity = registry.async_get(state.entity_id)
        device = entity.device_id if entity else None
        if kind in HAZARD_CLASSES:
            role = Role.HAZARD
        elif device in vehicles:
            # Trackers live on cars, but also on phones; doors only on cars.
            if kind not in DOOR_CLASSES | SHELL_CLASSES:
                continue
            role = Role.VEHICLE
        elif kind in DOOR_CLASSES:
            role = Role.ENTRY
        elif kind in SHELL_CLASSES:
            role = Role.PERIMETER
        elif kind in MOTION_CLASSES:
            if device in moving:
                continue  # one entity per physical motion sensor is enough
            if device:
                moving.add(device)
            role = Role.INTERIOR
        else:
            continue
        found[c.CONF_ROLES[role]].append(state.entity_id)
    return found


def _sensor_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(key, default=list): _entities("binary_sensor")
            for key in c.CONF_ROLES.values()
        }
    )


def _sensor_errors(data: Mapping[str, Any]) -> dict[str, str]:
    used = Counter(e for key in c.CONF_ROLES.values() for e in data.get(key, ()))
    if not used:
        return {"base": "no_sensors"}
    if max(used.values()) > 1:
        return {"base": "duplicate_sensor"}
    return {}


class KiaiConfigFlow(ConfigFlow, domain=c.DOMAIN):
    """First-time setup: pick sensors. Everything else has a safe default."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> KiaiOptionsFlow:
        """Return the options screens."""
        return KiaiOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Assign sensors to roles."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _sensor_errors(user_input)
            if not errors:
                return self.async_create_entry(
                    title=c.NAME, data={}, options=user_input
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                _sensor_schema(),
                suggest_sensors(self.hass) if user_input is None else user_input,
            ),
            errors=errors,
        )


class KiaiOptionsFlow(OptionsFlowWithReload):
    """Options, split into small screens."""

    @property
    def _current(self) -> dict[str, Any]:
        return {**c.DEFAULTS, **self.config_entry.options}

    def _save(self, changes: Mapping[str, Any]) -> ConfigFlowResult:
        return self.async_create_entry(data={**self.config_entry.options, **changes})

    def _form(
        self,
        step: str,
        fields: dict[str, Any],
        user_input: dict[str, Any] | None,
        errors: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        if user_input is not None and not errors:
            # A cleared field is simply missing, so fall back to "empty".
            empty = {key: [] if c.DEFAULTS[key] == [] else None for key in fields}
            return self._save({**empty, **user_input})
        schema = vol.Schema(
            {
                (
                    vol.Optional(key)
                    if c.DEFAULTS[key] is None or c.DEFAULTS[key] == []
                    else vol.Required(key)
                ): field
                for key, field in fields.items()
            }
        )
        return self.async_show_form(
            step_id=step,
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or self._current
            ),
            errors=errors,
        )

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the menu."""
        menu = ["sensors", "timing", "cameras", "responses", "presence", "health"]
        menu.append("add_code")
        if self._current[c.CONF_CODES]:
            menu.append("remove_code")
        return self.async_show_menu(step_id="init", menu_options=menu)

    async def async_step_sensors(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Reassign sensors."""
        return self._form(
            "sensors",
            {key: _entities("binary_sensor") for key in c.CONF_ROLES.values()},
            user_input,
            _sensor_errors(user_input) if user_input is not None else None,
        )

    async def async_step_timing(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Delays and arming rules."""
        return self._form(
            "timing",
            {
                c.CONF_EXIT_DELAY: _number(0, 300, "s"),
                **{key: _number(0, 300, "s") for key in c.CONF_ENTRY_DELAY.values()},
                c.CONF_TRIGGER_TIME: _number(30, 3600, "s"),
                c.CONF_CONFIRM_MOTION: sel.BooleanSelector(),
                c.CONF_CONFIRM_WINDOW: _number(10, 900, "s"),
                c.CONF_OPEN_POLICY: _choice(
                    c.CONF_OPEN_POLICY, c.POLICY_REFUSE, c.POLICY_BYPASS
                ),
                c.CONF_CODE_TO_ARM: sel.BooleanSelector(),
            },
            user_input,
        )

    async def async_step_cameras(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Evidence and privacy."""
        return self._form(
            "cameras",
            {
                c.CONF_CAMERAS: _entities("camera"),
                c.CONF_OPTIONAL_CAMERAS: _entities("camera"),
                c.CONF_RETENTION_DAYS: _number(1, 365, "d"),
                c.CONF_PRIVACY_SWITCHES: _entities("switch"),
                c.CONF_CAMERA_POWER: sel.BooleanSelector(),
            },
            user_input,
        )

    async def async_step_responses(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Phones, voice, lights and sirens."""
        phones = {
            name
            for name in self.hass.services.async_services_for_domain("notify")
            if name.startswith("mobile_app_")
        }
        phones |= set(self._current[c.CONF_NOTIFY])
        return self._form(
            "responses",
            {
                c.CONF_NOTIFY: sel.SelectSelector(
                    sel.SelectSelectorConfig(options=sorted(phones), multiple=True)
                ),
                c.CONF_TTS: _entities("tts", multiple=False),
                c.CONF_SPEAKERS: _entities("media_player"),
                c.CONF_SATELLITES: _entities("assist_satellite"),
                c.CONF_ALARM_VOLUME: _number(10, 100, "%"),
                c.CONF_LIGHTS: _entities("light"),
                c.CONF_SIRENS: _entities("siren", "switch"),
                c.CONF_VOICE_DELAY: _number(0, 300, "s"),
                c.CONF_SIREN_DELAY: _number(0, 300, "s"),
            },
            user_input,
        )

    async def async_step_presence(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """What to do when everyone leaves."""
        return self._form(
            "presence",
            {
                c.CONF_PERSONS: _entities("person"),
                c.CONF_PRESENCE_ACTION: _choice(
                    c.CONF_PRESENCE_ACTION,
                    c.PRESENCE_OFF,
                    c.PRESENCE_REMIND,
                    c.PRESENCE_ARM,
                ),
                c.CONF_PRESENCE_MINUTES: _number(1, 60, "min"),
            },
            user_input,
        )

    async def async_step_health(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """When to warn about devices."""
        return self._form(
            "health",
            {
                c.CONF_OFFLINE_MINUTES: _number(1, 1440, "min"),
                c.CONF_LOW_BATTERY: _number(1, 50, "%"),
            },
            user_input,
        )

    async def async_step_add_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add a person's PIN."""
        errors: dict[str, str] = {}
        codes = self._current[c.CONF_CODES]
        if user_input is not None:
            name, pin = user_input["name"].strip(), user_input["pin"]
            if not (pin.isascii() and pin.isdigit() and len(pin) >= MIN_PIN):
                errors["pin"] = "bad_pin"
            elif not name or any(code["name"] == name for code in codes):
                errors["name"] = "bad_name"
            elif await self.hass.async_add_executor_job(match_code, codes, pin):
                errors["pin"] = "pin_in_use"
            else:
                code = await self.hass.async_add_executor_job(make_code, name, pin)
                return self._save({c.CONF_CODES: [*codes, code]})
        return self.async_show_form(
            step_id="add_code",
            data_schema=vol.Schema(
                {
                    vol.Required("name"): sel.TextSelector(),
                    vol.Required("pin"): sel.TextSelector(
                        sel.TextSelectorConfig(type=sel.TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_remove_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Remove PINs."""
        codes = self._current[c.CONF_CODES]
        if user_input is not None:
            gone = set(user_input["names"])
            return self._save(
                {c.CONF_CODES: [x for x in codes if x["name"] not in gone]}
            )
        return self.async_show_form(
            step_id="remove_code",
            data_schema=vol.Schema(
                {
                    vol.Required("names"): sel.SelectSelector(
                        sel.SelectSelectorConfig(
                            options=[x["name"] for x in codes], multiple=True
                        )
                    )
                }
            ),
        )
