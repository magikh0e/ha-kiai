"""Setup and options screens."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector as sel
from homeassistant.util import slugify

from . import const as c
from .codes import make_code, match_code
from .engine import Mode, Role
from .evidence import area_of

HAZARD_CLASSES = {"moisture", "smoke", "gas", "carbon_monoxide"}
MOTION_CLASSES = {"motion", "occupancy", "presence", "moving"}
DOOR_CLASSES = {"door", "garage_door"}
SHELL_CLASSES = {"window", "opening"}
MIN_PIN = 4
PIN_FIELD = sel.TextSelector(sel.TextSelectorConfig(type=sel.TextSelectorType.PASSWORD))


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


def _choice(key: str, *options: str, dropdown: bool = False) -> sel.SelectSelector:
    mode = sel.SelectSelectorMode.DROPDOWN if dropdown else sel.SelectSelectorMode.LIST
    return sel.SelectSelector(
        sel.SelectSelectorConfig(options=list(options), translation_key=key, mode=mode)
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


def _readable(service: str) -> str:
    return service.removeprefix("mobile_app_").replace("_", " ").capitalize()


def _dashboards(hass: HomeAssistant) -> list[tuple[str, str]]:
    """Return the path and title of every dashboard."""
    data = hass.data.get(LOVELACE_DATA)
    return [
        (f"/{path}", (board.config or {}).get("title") or path)
        for path, board in (data.dashboards if data else {}).items()
        if path
    ]


def _pick(
    options: list[tuple[str, str]], *, multiple: bool = False, custom: bool = False
) -> Any:
    return sel.SelectSelector(
        sel.SelectSelectorConfig(
            options=[sel.SelectOptionDict(value=v, label=n) for v, n in options],
            multiple=multiple,
            custom_value=custom,
        )
    )


def _valid_pin(pin: str) -> bool:
    return pin.isascii() and pin.isdigit() and len(pin) >= MIN_PIN


def _new_id(name: str, zones: list[dict[str, Any]], codes: list[Any]) -> str:
    """Return an id for a new zone, or nothing if the name has no letters.

    Ids that a PIN is still limited to are not used again: that PIN was for a
    zone that is gone.
    """
    base = slugify(name.replace("\N{MODIFIER LETTER TURNED COMMA}", ""), separator="_")
    if not base or base == "unknown":
        return ""
    used = {zone["id"] for zone in zones} | {c.MAIN}
    used |= {zone_id for code in codes for zone_id in code.get("zones", ())}
    number = 1
    while (found := base if number == 1 else f"{base}_{number}") in used:
        number += 1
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


class KiaiOptionsFlow(OptionsFlow):
    """Options, split into small screens. Each one saves and returns to its menu."""

    _zone: dict[str, Any] | None = None  # the zone being edited
    _saved = False  # whether to say so on the next menu

    @property
    def _current(self) -> dict[str, Any]:
        return {**c.DEFAULTS, **self.config_entry.options}

    async def _save(self, changes: Mapping[str, Any], menu: str) -> ConfigFlowResult:
        entry, entries = self.config_entry, self.hass.config_entries
        if entries.async_update_entry(entry, options={**entry.options, **changes}):
            entries.async_schedule_reload(entry.entry_id)
        self._zone = None
        self._saved = True
        menus = {
            "init": self.async_step_init,
            "zones": self.async_step_zones,
            "codes": self.async_step_codes,
        }
        return await menus[menu]()

    def _note(self) -> dict[str, str]:
        """Return the confirmation to show above a menu, once."""
        saved, self._saved = self._saved, False
        return {"saved": "**Saved.** " if saved else ""}

    async def _form(
        self,
        step: str,
        fields: dict[str, Any],
        user_input: dict[str, Any] | None,
        errors: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        if user_input is not None and not errors:
            # A cleared field is simply missing, so fall back to "empty".
            empty = {key: [] if c.DEFAULTS[key] == [] else None for key in fields}
            return await self._save({**empty, **user_input}, "init")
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
        now = self._current
        hub = getattr(self.config_entry, "runtime_data", None)

        def count(*keys: str) -> str:
            return str(sum(len(now[key]) for key in keys))

        return self.async_show_menu(
            step_id="init",
            description_placeholders={
                **self._note(),
                "sensors": count(*c.CONF_ROLES.values()),
                "zones": count(c.CONF_ZONES),
                "codes": count(c.CONF_CODES),
                "exit": f"{now[c.CONF_EXIT_DELAY]:g}",
                "entry": f"{now[c.CONF_ENTRY_DELAY[Mode.AWAY]]:g}",
                "phones": count(c.CONF_NOTIFY),
                "speakers": count(c.CONF_SPEAKERS, c.CONF_SATELLITES),
                "lights": count(c.CONF_LIGHTS),
                "sirens": count(c.CONF_SIRENS),
                "cameras": count(c.CONF_CAMERAS),
                "persons": count(c.CONF_PERSONS),
                "offline": f"{now[c.CONF_OFFLINE_MINUTES]:g}",
                "battery": f"{now[c.CONF_LOW_BATTERY]:g}",
                "test_mode": "On" if hub is None or hub.test_mode else "Off",
            },
            menu_options=[
                "sensors",
                "zones",
                "codes",
                "timing",
                "responses",
                "cameras",
                "presence",
                "health",
                "test_mode",
            ],
        )

    async def async_step_test_mode(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Switch test mode. The switch itself cannot ask for a PIN."""
        errors: dict[str, str] = {}
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        hub = self.config_entry.runtime_data
        if user_input is not None:
            on = user_input["enabled"]
            if on == hub.test_mode:
                return await self.async_step_init()
            try:
                await hub.async_change_test_mode(on, user_input.get("pin"), "settings")
            except ServiceValidationError as err:
                errors["base"] = err.translation_key or "unknown"
            else:
                self._saved = True
                return await self.async_step_init()
        fields: dict[Any, Any] = {vol.Required("enabled"): sel.BooleanSelector()}
        if self._current[c.CONF_CODES] and not hub.test_mode:
            fields[vol.Optional("pin")] = PIN_FIELD
        shown = {"enabled": (user_input or {}).get("enabled", hub.test_mode)}
        return self.async_show_form(
            step_id="test_mode",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(fields), shown),
            errors=errors,
        )

    async def async_step_zones(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the zone menu."""
        menu = ["add_zone"]
        if self._current[c.CONF_ZONES]:
            menu += ["edit_zone", "remove_zone"]
        return self.async_show_menu(
            step_id="zones",
            menu_options=[*menu, "init"],
            description_placeholders=self._note(),
        )

    async def async_step_codes(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the PIN menu."""
        menu = ["add_code"]
        if self._current[c.CONF_CODES]:
            menu += ["change_code", "remove_code"]
        return self.async_show_menu(
            step_id="codes",
            menu_options=[*menu, "init"],
            description_placeholders=self._note(),
        )

    async def async_step_sensors(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Reassign sensors."""
        return await self._form(
            "sensors",
            {key: _entities("binary_sensor") for key in c.CONF_ROLES.values()},
            user_input,
            _sensor_errors(user_input) if user_input is not None else None,
        )

    async def async_step_timing(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Delays and arming rules."""
        return await self._form(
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
        return await self._form(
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
        names = {
            f"mobile_app_{slugify(name)}": name
            for entry in self.hass.config_entries.async_entries("mobile_app")
            if (name := entry.data.get("device_name"))
        }
        errors = {}
        if user_input and (path := user_input.get(c.CONF_DASHBOARD)):
            # A path on this Home Assistant, never another site.
            user_input[c.CONF_DASHBOARD] = path = path.strip()
            if not re.fullmatch(r"/[\w-][\w/?=&.-]*", path):
                errors[c.CONF_DASHBOARD] = "bad_path"
        return await self._form(
            "responses",
            {
                c.CONF_NOTIFY: _pick(
                    [
                        (phone, names.get(phone) or _readable(phone))
                        for phone in sorted(phones)
                    ],
                    multiple=True,
                ),
                c.CONF_DASHBOARD: _pick(_dashboards(self.hass), custom=True),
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
            errors,
        )

    async def async_step_presence(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """What to do when everyone leaves."""
        return await self._form(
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
        return await self._form(
            "health",
            {
                c.CONF_OFFLINE_MINUTES: _number(1, 1440, "min"),
                c.CONF_LOW_BATTERY: _number(1, 50, "%"),
            },
            user_input,
        )

    async def async_step_add_zone(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Start a new zone."""
        self._zone = None
        return await self._zone_form("add_zone", user_input)

    async def async_step_edit_zone(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose a zone to change."""
        zones = self._current[c.CONF_ZONES]
        if user_input is not None:
            self._zone = next(z for z in zones if z["id"] == user_input["zone"])
            return await self.async_step_zone()
        return self.async_show_form(
            step_id="edit_zone",
            data_schema=vol.Schema(
                {vol.Required("zone"): _pick([(z["id"], z["name"]) for z in zones])}
            ),
            last_step=False,
        )

    def _zone_errors(self, zone: Mapping[str, Any]) -> dict[str, str]:
        others = [z for z in self._current[c.CONF_ZONES] if z["id"] != zone["id"]]
        taken = {z["name"].casefold() for z in others} | {c.MAIN_NAME.casefold()}
        if not zone["id"] or zone["name"].casefold() in taken:
            return {"name": "bad_name"}
        areas = set(zone[c.CONF_AREAS])
        if any(areas & set(z[c.CONF_AREAS]) for z in others):
            return {c.CONF_AREAS: "area_taken"}
        sensors = (e for key in c.CONF_ROLES.values() for e in self._current[key])
        if not any(area_of(self.hass, e) in areas for e in sensors):
            return {c.CONF_AREAS: "no_sensors_there"}
        return {}

    async def async_step_zone(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the chosen zone."""
        return await self._zone_form("zone", user_input)

    async def _zone_form(
        self, step: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """Name a zone, give it areas, and say how it follows the house."""
        errors: dict[str, str] = {}
        zones = self._current[c.CONF_ZONES]
        if user_input is not None:
            name = user_input["name"].strip()
            zone = {
                c.CONF_AREAS: [],
                **user_input,
                "name": name,
                # Kept when renamed, so the panel stays the same entity.
                "id": self._zone["id"]
                if self._zone
                else _new_id(name, zones, self._current[c.CONF_CODES]),
            }
            errors = self._zone_errors(zone)
            if not errors:
                if self._zone:
                    zones = [zone if z["id"] == zone["id"] else z for z in zones]
                else:
                    zones = [*zones, zone]
                return await self._save({c.CONF_ZONES: zones}, "zones")
        follow = [c.STAY, *(mode.value for mode in Mode)]
        schema = vol.Schema(
            {
                vol.Required("name"): sel.TextSelector(),
                vol.Optional(c.CONF_AREAS): sel.AreaSelector(
                    sel.AreaSelectorConfig(multiple=True)
                ),
                **{
                    vol.Required(key): _choice("follow", *follow, dropdown=True)
                    for key in c.CONF_WHEN.values()
                },
                vol.Required(c.CONF_WHEN_DISARMED): _choice(
                    c.CONF_WHEN_DISARMED, c.STAY, c.DISARM
                ),
                vol.Required(c.CONF_CONFIRM_MOTION): sel.BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id=step,
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or {**c.ZONE_DEFAULTS, **(self._zone or {})}
            ),
            errors=errors,
        )

    async def async_step_remove_zone(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Hand a zone's sensors back to the house."""
        zones = self._current[c.CONF_ZONES]
        errors = {}
        if user_input is not None and not user_input.get("zones"):
            errors["zones"] = "pick_one"
        elif user_input is not None:
            gone = set(user_input["zones"])
            left = [z for z in zones if z["id"] not in gone]
            return await self._save({c.CONF_ZONES: left}, "zones")
        options = [(z["id"], z["name"]) for z in zones]
        return self.async_show_form(
            step_id="remove_zone",
            data_schema=vol.Schema(
                # Optional, because a required list opens with its first item ticked.
                {vol.Optional("zones"): _pick(options, multiple=True)}
            ),
            errors=errors,
        )

    async def async_step_add_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add a person's PIN."""
        errors: dict[str, str] = {}
        codes = self._current[c.CONF_CODES]
        if user_input is not None:
            name, pin = user_input["name"].strip(), user_input["pin"]
            limits = user_input.get("zones", [])
            if not _valid_pin(pin):
                errors["pin"] = "bad_pin"
            elif not name or any(code["name"] == name for code in codes):
                errors["name"] = "bad_name"
            elif await self.hass.async_add_executor_job(match_code, codes, pin):
                errors["pin"] = "pin_in_use"
            elif limits and all(code.get("zones") for code in codes):
                # Someone must always be able to disarm everything.
                errors["base"] = "need_full_pin"
            else:
                code = await self.hass.async_add_executor_job(
                    make_code, name, pin, limits
                )
                return await self._save({c.CONF_CODES: [*codes, code]}, "codes")
        fields: dict[Any, Any] = {
            vol.Required("name"): sel.TextSelector(),
            vol.Required("pin"): PIN_FIELD,
        }
        if zones := self._current[c.CONF_ZONES]:
            fields[vol.Optional("zones")] = _pick(
                [(c.MAIN, c.MAIN_NAME), *((z["id"], z["name"]) for z in zones)],
                multiple=True,
            )
        # Everything but the PIN is kept after a mistake.
        typed = {k: v for k, v in (user_input or {}).items() if k != "pin"}
        return self.async_show_form(
            step_id="add_code",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(fields), typed),
            errors=errors,
        )

    async def async_step_change_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Give someone a new PIN."""
        errors: dict[str, str] = {}
        codes = self._current[c.CONF_CODES]
        if user_input is not None:
            name, pin = user_input["name"], user_input["pin"]
            others = [code for code in codes if code["name"] != name]
            if not _valid_pin(pin):
                errors["pin"] = "bad_pin"
            elif await self.hass.async_add_executor_job(match_code, others, pin):
                errors["pin"] = "pin_in_use"
            else:
                limits = next(x for x in codes if x["name"] == name).get("zones", [])
                new = await self.hass.async_add_executor_job(
                    make_code, name, pin, limits
                )
                codes = [new if code["name"] == name else code for code in codes]
                return await self._save({c.CONF_CODES: codes}, "codes")
        schema = vol.Schema(
            {
                vol.Required("name"): _pick([(x["name"], x["name"]) for x in codes]),
                vol.Required("pin"): PIN_FIELD,
            }
        )
        typed = {"name": user_input["name"]} if user_input else {}
        return self.async_show_form(
            step_id="change_code",
            data_schema=self.add_suggested_values_to_schema(schema, typed),
            errors=errors,
        )

    async def async_step_remove_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Remove PINs."""
        errors: dict[str, str] = {}
        codes = self._current[c.CONF_CODES]
        if user_input is not None and not user_input.get("names"):
            errors["names"] = "pick_one"
        elif user_input is not None:
            gone = set(user_input["names"])
            left = [x for x in codes if x["name"] not in gone]
            if left and all(x.get("zones") for x in left):
                errors["base"] = "keep_full_pin"
            else:
                return await self._save({c.CONF_CODES: left}, "codes")
        return self.async_show_form(
            step_id="remove_code",
            data_schema=vol.Schema(
                {
                    vol.Optional("names"): sel.SelectSelector(
                        sel.SelectSelectorConfig(
                            options=[x["name"] for x in codes], multiple=True
                        )
                    )
                }
            ),
            errors=errors,
        )
