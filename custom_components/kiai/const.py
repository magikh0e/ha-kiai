"""Constants for Kiaʻi."""

from __future__ import annotations

from typing import Any, Final

from .engine import Mode, Role

DOMAIN: Final = "kiai"
NAME: Final = "Kiaʻi"
EVENT: Final = "kiai_event"
STORAGE_VERSION: Final = 1
EVIDENCE_DIR: Final = "kiai_evidence"
LIVE_VIEW: Final = "camera.kiai_live_view"

# Sensors: one option per role, holding a list of entity ids.
CONF_ROLES: Final = {
    Role.ENTRY: "entry_sensors",
    Role.PERIMETER: "perimeter_sensors",
    Role.INTERIOR: "interior_sensors",
    Role.HAZARD: "hazard_sensors",
    Role.VEHICLE: "vehicle_sensors",
}

# Timing and rules
CONF_EXIT_DELAY: Final = "exit_delay"
CONF_ENTRY_DELAY: Final = {
    Mode.HOME: "entry_delay_home",
    Mode.NIGHT: "entry_delay_night",
    Mode.AWAY: "entry_delay_away",
    Mode.VACATION: "entry_delay_vacation",
}
CONF_TRIGGER_TIME: Final = "trigger_time"
CONF_CONFIRM_MOTION: Final = "confirm_motion"
CONF_CONFIRM_WINDOW: Final = "confirm_window"
CONF_OPEN_POLICY: Final = "open_policy"
CONF_CODE_TO_ARM: Final = "code_to_arm"
POLICY_REFUSE: Final = "refuse"
POLICY_BYPASS: Final = "bypass"

# Cameras
CONF_CAMERAS: Final = "cameras"
CONF_OPTIONAL_CAMERAS: Final = "optional_cameras"
CONF_RETENTION_DAYS: Final = "retention_days"
CONF_PRIVACY_SWITCHES: Final = "privacy_switches"
CONF_CAMERA_POWER: Final = "camera_power"

# Responses
CONF_NOTIFY: Final = "notify"
CONF_DASHBOARD: Final = "dashboard"
CONF_TTS: Final = "tts_entity"
CONF_SPEAKERS: Final = "speakers"
CONF_SATELLITES: Final = "satellites"
CONF_ALARM_VOLUME: Final = "alarm_volume"
CONF_LIGHTS: Final = "lights"
CONF_SIRENS: Final = "sirens"
CONF_VOICE_DELAY: Final = "voice_delay"
CONF_SIREN_DELAY: Final = "siren_delay"

# Presence
CONF_PERSONS: Final = "persons"
CONF_PRESENCE_ACTION: Final = "presence_action"
CONF_PRESENCE_MINUTES: Final = "presence_minutes"
PRESENCE_OFF: Final = "off"
PRESENCE_REMIND: Final = "remind"
PRESENCE_ARM: Final = "arm"

# Health
CONF_OFFLINE_MINUTES: Final = "offline_minutes"
CONF_LOW_BATTERY: Final = "low_battery"

CONF_CODES: Final = "codes"

# Zones: parts of the property with their own panel. Everything that is not in
# one belongs to the house, which the zones follow.
CONF_ZONES: Final = "zones"
CONF_AREAS: Final = "areas"
MAIN: Final = "main"
MAIN_NAME: Final = "House"
CONF_WHEN_DISARMED: Final = "when_disarmed"
CONF_WHEN: Final = {mode: f"when_{mode.value}" for mode in Mode}
STAY: Final = "stay"
DISARM: Final = "disarm"
ZONE_DEFAULTS: Final[dict[str, Any]] = {
    CONF_AREAS: [],
    CONF_CONFIRM_MOTION: False,
    CONF_WHEN_DISARMED: STAY,
    CONF_WHEN[Mode.HOME]: Mode.AWAY.value,
    CONF_WHEN[Mode.NIGHT]: Mode.AWAY.value,
    CONF_WHEN[Mode.AWAY]: Mode.AWAY.value,
    CONF_WHEN[Mode.VACATION]: Mode.VACATION.value,
}

DEFAULTS: Final[dict[str, Any]] = {
    **{key: [] for key in CONF_ROLES.values()},
    CONF_EXIT_DELAY: 30,
    CONF_ENTRY_DELAY[Mode.HOME]: 0,
    CONF_ENTRY_DELAY[Mode.NIGHT]: 20,
    CONF_ENTRY_DELAY[Mode.AWAY]: 20,
    CONF_ENTRY_DELAY[Mode.VACATION]: 20,
    CONF_TRIGGER_TIME: 300,
    CONF_CONFIRM_MOTION: True,
    CONF_CONFIRM_WINDOW: 120,
    CONF_OPEN_POLICY: POLICY_REFUSE,
    CONF_CODE_TO_ARM: False,
    CONF_CAMERAS: [],
    CONF_OPTIONAL_CAMERAS: [],
    CONF_RETENTION_DAYS: 14,
    CONF_PRIVACY_SWITCHES: [],
    CONF_CAMERA_POWER: False,
    CONF_NOTIFY: [],
    CONF_DASHBOARD: None,
    CONF_TTS: None,
    CONF_SPEAKERS: [],
    CONF_SATELLITES: [],
    CONF_ALARM_VOLUME: 80,
    CONF_LIGHTS: [],
    CONF_SIRENS: [],
    CONF_VOICE_DELAY: 5,
    CONF_SIREN_DELAY: 15,
    CONF_PERSONS: [],
    CONF_PRESENCE_ACTION: PRESENCE_OFF,
    CONF_PRESENCE_MINUTES: 5,
    CONF_OFFLINE_MINUTES: 10,
    CONF_LOW_BATTERY: 15,
    CONF_CODES: [],
    CONF_ZONES: [],
}
