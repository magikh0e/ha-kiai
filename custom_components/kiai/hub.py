"""Connects the alarm engine to Home Assistant."""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    STATE_HOME,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.core import Event as HAEvent
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_call_later,
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import const as c
from .codes import Lockout, match_code
from .engine import (
    UNOCCUPIED,
    Engine,
    Event,
    Kind,
    Mode,
    Role,
    Sensor,
    Settings,
    State,
    Status,
)
from .evidence import Evidence, Moment, area_of
from .outage import Outage
from .phone_buttons import PhoneButtons
from .responder import Responder

_LOGGER = logging.getLogger(__name__)

LOG_SIZE = 50
CAPTURE_ON = frozenset({Kind.PENDING, Kind.TRIGGERED, Kind.UNCONFIRMED, Kind.ACTIVITY})
CAPTURE_GAP = 20  # seconds between capture bursts while an alarm is sounding
MOVEMENT_GAP = 60  # seconds between alerts about the same unconfirmed sensor
REFUSAL_TIME = 120  # seconds that "Arm anyway" is offered after a refusal
SETTLED = frozenset(
    {Kind.ARMING, Kind.ARMED, Kind.DISARMED, Kind.PENDING, Kind.TRIGGERED}
)
ALARM_EDGES = frozenset({Kind.TRIGGERED, Kind.REARMED, Kind.DISARMED})
MARKUP = re.compile(r"[\[\]<>|`\r\n]+")

type KiaiConfigEntry = ConfigEntry[Hub]


def _now() -> float:
    return dt_util.utcnow().timestamp()


def _status(value: str | None) -> Status:
    if value == STATE_ON:
        return Status.OPEN
    if value == STATE_OFF:
        return Status.CLOSED
    return Status.UNKNOWN


@dataclass(slots=True)
class Zone:
    """A part of the property with its own panel. The house is one too."""

    id: str
    name: str
    engine: Engine
    # What to do when the house changes, by CONF_WHEN option. Empty: the house.
    follow: Mapping[str, str] = field(default_factory=dict)
    # Pictures of an entry delay, deleted if it turns out to be a homecoming.
    session_files: list[str] = field(default_factory=list)
    trips: int = 0
    # Groups the pictures of one entry delay and the alarm that follows.
    moment: str | None = None

    @property
    def is_main(self) -> bool:
        """Return whether this is the house."""
        return self.id == c.MAIN

    @property
    def watching(self) -> bool:
        """Return whether nobody should be inside."""
        engine = self.engine
        return engine.state is State.TRIGGERED or (
            engine.state in (State.ARMED, State.PENDING) and engine.mode in UNOCCUPIED
        )

    def target(self, mode: Mode) -> Mode | None:
        """Return the mode to follow the house into, if any."""
        value = self.follow.get(c.CONF_WHEN[mode], c.STAY)
        return None if value == c.STAY else Mode(value)


@dataclass(frozen=True, slots=True)
class Refusal:
    """A request to arm that open or offline sensors stood in the way of."""

    zone: Zone
    mode: Mode
    plan: tuple[tuple[Zone, Mode], ...]
    owner: str | None  # whose PIN was entered with it
    source: str | None  # the user who asked


class Hub:
    """Owns the engines, their timer, and everything that reacts to them."""

    def __init__(self, hass: HomeAssistant, entry: KiaiConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.options: dict[str, Any] = {**c.DEFAULTS, **entry.options}
        self.zones = self._build_zones()
        self.main = self.zones[0]
        self._zone_of_sensor = {
            entity_id: zone for zone in self.zones for entity_id in zone.engine.sensors
        }
        self.evidence = Evidence(hass, self.options)
        self.responder = Responder(hass, self)
        self.buttons = PhoneButtons(hass, self)
        self.outage = Outage(hass, self)
        self.test_mode = True
        self.silenced = False
        self.log: list[dict[str, Any]] = []
        self.offline: dict[str, float] = {}
        self.low_battery: dict[str, float] = {}
        self.live_sensor: str | None = None
        self.live_since: datetime | None = None
        self._live_camera: str | None = None
        self._store: Store[dict[str, Any]] = Store(
            hass, c.STORAGE_VERSION, f"{c.DOMAIN}.{entry.entry_id}", private=True
        )
        self._lockout = Lockout()
        self._code_lock = asyncio.Lock()
        self._last_movement: dict[str, float] = {}
        self._listeners: set[CALLBACK_TYPE] = set()
        self._unsubs: list[CALLBACK_TYPE] = []
        self._timer: CALLBACK_TYPE | None = None
        self._due = 0.0
        self._presence_timer: CALLBACK_TYPE | None = None
        self._warned: set[str] = set()
        self._refusal: Refusal | None = None
        self._refusal_timer: CALLBACK_TYPE | None = None
        self._last_capture = 0.0

    @staticmethod
    def now() -> float:
        """Return the time the engines go by."""
        return _now()

    # ---- setup -----------------------------------------------------------

    def _build_zones(self) -> list[Zone]:
        """Return the house, followed by the configured zones."""
        self._zone_of_area = {
            area: config["id"]
            for config in self.options[c.CONF_ZONES]
            for area in config[c.CONF_AREAS]
        }
        sensors: dict[str, list[Sensor]] = {}
        registry = er.async_get(self.hass)
        for role, key in c.CONF_ROLES.items():
            for entity_id in self.options[key]:
                entity = registry.async_get(entity_id)
                group = (entity.device_id if entity else None) or entity_id
                sensors.setdefault(self.zone_id(entity_id), []).append(
                    Sensor(entity_id, role, group)
                )
        settings = self._settings()
        zones = [Zone(c.MAIN, c.MAIN_NAME, Engine(sensors.get(c.MAIN, ()), settings))]
        for stored in self.options[c.CONF_ZONES]:
            config = {**c.ZONE_DEFAULTS, **stored}
            rules = replace(settings, confirm_motion=config[c.CONF_CONFIRM_MOTION])
            engine = Engine(sensors.get(config["id"], ()), rules)
            zones.append(Zone(config["id"], config["name"], engine, config))
        return zones

    def zone_id(self, entity_id: str) -> str:
        """Return the zone an entity belongs to, going by its area."""
        if not self._zone_of_area:
            return c.MAIN
        return self._zone_of_area.get(area_of(self.hass, entity_id) or "", c.MAIN)

    @property
    def split(self) -> bool:
        """Return whether there is more than the house."""
        return len(self.zones) > 1

    @property
    def sensors(self) -> list[str]:
        """Return every sensor in every zone."""
        return list(self._zone_of_sensor)

    @property
    def hazards(self) -> list[str]:
        """Return active hazard sensors in every zone."""
        return [e for zone in self.zones for e in zone.engine.hazards]

    @property
    def sounding(self) -> bool:
        """Return whether the alarm is going off in any zone."""
        return any(z.engine.state is State.TRIGGERED for z in self.zones)

    @property
    def disarmed(self) -> bool:
        """Return whether every zone is disarmed."""
        return all(z.engine.state is State.DISARMED for z in self.zones)

    @property
    def countdown(self) -> float | None:
        """Return when to have disarmed by, or else when everyone must be out."""
        ends: dict[State, list[float]] = {State.PENDING: [], State.ARMING: []}
        for zone in self.zones:
            if zone.engine.state in ends and zone.engine.deadline:
                ends[zone.engine.state].append(zone.engine.deadline)
        if ends[State.PENDING]:
            return min(ends[State.PENDING])
        return max(ends[State.ARMING], default=None)

    @property
    def can_alert(self) -> bool:
        """Return whether an alarm would reach anyone."""
        o = self.options
        return bool(
            o[c.CONF_NOTIFY]
            or o[c.CONF_SIRENS]
            or o[c.CONF_LIGHTS]
            or o[c.CONF_SATELLITES]
            or (o[c.CONF_SPEAKERS] and o[c.CONF_TTS])
        )

    def _settings(self) -> Settings:
        o = self.options
        return Settings(
            exit_delay=o[c.CONF_EXIT_DELAY],
            entry_delay={mode: o[key] for mode, key in c.CONF_ENTRY_DELAY.items()},
            trigger_time=o[c.CONF_TRIGGER_TIME],
            confirm_motion=o[c.CONF_CONFIRM_MOTION],
            confirm_window=o[c.CONF_CONFIRM_WINDOW],
        )

    async def async_start(self) -> None:
        """Restore state and start watching."""
        stored = await self._store.async_load()
        lost = stored is None and self.entry.data.get("started")
        if not self.entry.data.get("started"):
            self.hass.config_entries.async_update_entry(
                self.entry, data={**self.entry.data, "started": True}
            )
        saved: dict[str, dict[str, Any]] = {}
        if stored:
            self.test_mode = stored.get("test_mode", True)
            self.log = stored.get("log", [])
            self.silenced = stored.get("silenced", False)
            self.responder.load(stored.get("before", {}))
            try:
                self.buttons.load(stored.get("buttons", {}))
            except AttributeError, KeyError, ValueError, TypeError:
                _LOGGER.warning("Buttons on earlier alerts no longer work")
            saved = {c.MAIN: stored, **stored.get("zones", {})}
        for zone in self.zones:
            if zone.id not in saved:
                continue
            zone.session_files = saved[zone.id].get("session_files", [])
            try:
                zone.engine.load(saved[zone.id]["engine"])
            except KeyError, ValueError, TypeError:
                _LOGGER.exception("Could not restore the alarm state; it is disarmed")
                lost = True
        was_triggered = self.sounding
        self.silenced = self.silenced and was_triggered
        self._unsubs.append(self.buttons.async_listen())

        now = _now()
        events: list[tuple[Zone, Event]] = []
        for zone in self.zones:
            # Read sensors before acting on a deadline that passed while Home
            # Assistant was down, so arming can see which doors are open.
            for entity_id in zone.engine.sensors:
                if state := self.hass.states.get(entity_id):
                    # `update` settles deadlines first, so hold this one back.
                    engine = zone.engine
                    deadline, engine.deadline = engine.deadline, None
                    found = engine.update(entity_id, _status(state.state), now)
                    events += [(zone, event) for event in found]
                    engine.deadline = engine.deadline or deadline
            events += [(zone, event) for event in zone.engine.tick(now)]
        if saved and saved.keys() != {zone.id for zone in self.zones}:
            events += self._adopt(saved, now)
            self._changed()

        if self.sensors:
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, self.sensors, self._sensor_changed
                )
            )
        if self.split:
            for kind in (
                er.EVENT_ENTITY_REGISTRY_UPDATED,
                dr.EVENT_DEVICE_REGISTRY_UPDATED,
            ):
                self._unsubs.append(
                    self.hass.bus.async_listen(kind, self._registry_changed)
                )
        if self.options[c.CONF_PERSONS]:
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, self.options[c.CONF_PERSONS], self._person_changed
                )
            )
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._check_health, timedelta(minutes=1)
            )
        )
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self.evidence.async_cleanup, timedelta(hours=6)
            )
        )
        await self.evidence.async_load()
        await self.evidence.async_cleanup()
        self._check_health()

        if (was_triggered or self.responder.owes) and not any(
            e.kind is Kind.TRIGGERED for _, e in events
        ):
            # Sirens and speakers may not be loaded yet during startup.
            self._unsubs.append(async_at_started(self.hass, self._resume))
        self._process(events)
        await self.outage.async_start()
        if lost:
            self._unsubs.append(async_at_started(self.hass, self._state_lost))
        blinds = [*self.options[c.CONF_PRIVACY_SWITCHES]]
        if self.options[c.CONF_CAMERA_POWER]:
            blinds += self.options[c.CONF_CAMERAS]
        if blinds:
            self._unsubs.append(
                async_track_state_change_event(self.hass, blinds, self._blind_changed)
            )
            self._unsubs.append(async_at_started(self.hass, self._renew_privacy))

    @callback
    def _state_lost(self, _: HomeAssistant) -> None:
        """Say so when the alarm may have been armed and no longer is."""
        self._record("state_lost", "The saved alarm state was lost")
        self.async_schedule_save()
        self.responder.state_lost()
        self._publish()

    @callback
    def _renew_privacy(self, _: HomeAssistant) -> None:
        """Put every privacy switch where it belongs."""
        for zone in self.zones:
            self.responder.privacy(zone, not zone.watching)

    @callback
    def _blind_changed(self, event: HAEvent[EventStateChangedData]) -> None:
        """Set a privacy switch that was offline when it should have changed."""
        gone = (None, STATE_UNAVAILABLE, STATE_UNKNOWN)
        old, new = event.data["old_state"], event.data["new_state"]
        if (old.state if old else None) in gone and new and new.state not in gone:
            zone_id = self.zone_id(event.data["entity_id"])
            zone = next(z for z in self.zones if z.id == zone_id)
            self.responder.privacy(zone, not zone.watching)

    @callback
    def _adopt(self, saved: Mapping[str, Any], now: float) -> list[tuple[Zone, Event]]:
        """Let new zones follow the house.

        Their sensors were the house's until now. If the house is armed they
        must not end up unguarded.
        """
        mode = self.main.engine.mode
        if mode is None:
            return []
        return [
            (zone, event)
            for zone in self.zones
            if zone.id not in saved
            for event in zone.engine.arm(
                zone.target(mode) or mode, now, force=True, exit_delay=False
            )
        ]

    @callback
    def _registry_changed(self, _: HAEvent[Any]) -> None:
        """Start again when a sensor has moved to another zone."""
        if any(
            self.zone_id(entity_id) != zone.id
            for entity_id, zone in self._zone_of_sensor.items()
        ):
            self.hass.config_entries.async_schedule_reload(self.entry.entry_id)

    @callback
    def _resume(self, _: HomeAssistant) -> None:
        if self.sounding and not self.silenced:
            # Restarted mid-alarm: carry on sounding.
            self.responder.alarm_started()
        else:
            # It ended or was silenced; a siren may still be on.
            self.responder.alarm_stopped(force=True)

    async def async_stop(self) -> None:
        """Stop watching. Silences outputs; a restored alarm restarts them."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._cancel_timer()
        self._cancel_presence()
        self._forget_refusal()
        await self.responder.async_shutdown()
        await self.outage.async_stop()
        await self.async_save()

    async def async_save(self) -> None:
        """Save everything that must survive a restart."""
        await self._store.async_save(self._dump())

    @callback
    def async_schedule_save(self) -> None:
        """Save without waiting for it."""
        self.hass.async_create_task(self.async_save())

    def _dump(self) -> dict[str, Any]:
        return {
            "engine": self.main.engine.dump(),
            "session_files": self.main.session_files,
            "zones": {
                zone.id: {
                    "engine": zone.engine.dump(),
                    "session_files": zone.session_files,
                }
                for zone in self.zones[1:]
            },
            "test_mode": self.test_mode,
            "silenced": self.silenced,
            "buttons": self.buttons.dump(),
            "before": self.responder.dump(),
            "log": self.log,
        }

    # ---- listeners -------------------------------------------------------

    @callback
    def async_listen(self, listener: CALLBACK_TYPE) -> Callable[[], None]:
        """Call `listener` whenever anything the entities show changes."""
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    @callback
    def _publish(self) -> None:
        for listener in list(self._listeners):
            listener()

    def name(self, entity_id: str | None) -> str:
        """Return a readable name for an entity."""
        if not entity_id:
            return "Panic"
        state = self.hass.states.get(entity_id)
        # Names end up in notifications and markdown cards: keep them plain.
        return MARKUP.sub(" ", state.name if state else entity_id)

    def names(self, entity_ids: Any) -> str:
        """Return readable names, comma separated."""
        return ", ".join(self.name(e) for e in entity_ids)

    # ---- inputs ----------------------------------------------------------

    @callback
    def _sensor_changed(self, event: HAEvent[EventStateChangedData]) -> None:
        new, old = event.data["new_state"], event.data["old_state"]
        # A sensor coming back online already open has not just tripped.
        if new and old and new.state == STATE_ON and old.state == STATE_OFF:
            self._follow(event.data["entity_id"])
        zone = self._zone_of_sensor[event.data["entity_id"]]
        found = zone.engine.update(
            event.data["entity_id"], _status(new.state if new else None), _now()
        )
        self._process([(zone, item) for item in found])

    @property
    def live_camera(self) -> str | None:
        """Return the camera to watch: the last one near a tripped sensor."""
        if self._live_camera:
            return self._live_camera
        return next(iter(self.evidence.cameras_for(None)), None)

    @callback
    def _follow(self, entity_id: str) -> None:
        """Point the live view at a tripped sensor, if a camera is near it."""
        if camera := self.evidence.camera_near(entity_id):
            self._live_camera = camera
            self.live_sensor = entity_id
            self.live_since = dt_util.utcnow()

    @callback
    def _tick(self, _: datetime) -> None:
        self._timer = None
        # The loop clock and wall clock can differ by a hair; never miss.
        now = max(_now(), self._due)
        self._process([(z, e) for z in self.zones for e in z.engine.tick(now)])

    def _allowed(self, owner: str | None, zone: Zone) -> bool:
        """Return whether someone's code works in a zone."""
        codes = self.options[c.CONF_CODES]
        if not codes:
            return True
        return any(
            code["name"] == owner
            and (not code.get("zones") or zone.id in code["zones"])
            for code in codes
        )

    async def async_check_code(
        self, code: str | None, zone: Zone, source: str | None = None
    ) -> str | None:
        """Return the owner of a code, or raise if it does not work here.

        `source` is the id of the user who entered it.
        """
        if not self.options[c.CONF_CODES]:
            return None
        # One at a time, or many guesses at once would all beat the lockout.
        async with self._code_lock:
            return await self._check_code(code, zone, source or "")

    async def _check_code(self, code: str | None, zone: Zone, source: str) -> str:
        codes = self.options[c.CONF_CODES]
        if self._lockout.locked(source, _now()):
            raise ServiceValidationError(
                translation_domain=c.DOMAIN, translation_key="locked_out"
            )
        if not code:
            # A missing entry, not a guess.
            raise ServiceValidationError(
                translation_domain=c.DOMAIN, translation_key="missing_code"
            )
        owner = await self.hass.async_add_executor_job(match_code, codes, code)
        if owner is None:
            if self._lockout.failed(source, _now()):
                self._record("lockout", "Too many wrong PINs")
                self.async_schedule_save()
                self.responder.lockout()
            raise ServiceValidationError(
                translation_domain=c.DOMAIN, translation_key="wrong_code"
            )
        if not self._allowed(owner, zone):
            raise ServiceValidationError(
                translation_domain=c.DOMAIN,
                translation_key="wrong_zone",
                translation_placeholders={"zone": zone.name},
            )
        return owner

    async def async_arm(
        self,
        mode: Mode,
        code: str | None = None,
        *,
        force: bool = False,
        by: str | None = None,
        zone: Zone | None = None,
        source: str | None = None,
    ) -> None:
        """Arm on someone's request."""
        zone = zone or self.main
        owner = None
        # Moving between armed modes can lower protection, so it needs a code.
        if self.options[c.CONF_CODE_TO_ARM] or zone.engine.state is not State.DISARMED:
            owner = await self.async_check_code(code, zone, source)
        self._arm(zone, mode, force=force, by=owner or by, owner=owner, source=source)

    @property
    def refusal(self) -> Refusal | None:
        """Return the last refused request, while something is still in its way."""
        refusal = self._refusal
        return refusal if refusal and self._blockers(refusal.plan) else None

    def skipping(self, refusal: Refusal) -> str:
        """Return the names of the sensors that arming anyway would skip."""
        return self.names(self._blocking(refusal.plan))

    @staticmethod
    def _blocking(plan: Iterable[tuple[Zone, Mode]]) -> list[str]:
        """Return the sensors that stand in the way of arming."""
        return [
            entity_id
            for zone, mode in plan
            if not zone.engine.is_set(mode)
            for found in zone.engine.blockers(mode)
            for entity_id in found
        ]

    def ready_modes(self) -> list[Mode]:
        """Return the modes the house can be armed in without skipping anything."""
        return [
            mode
            for mode in Mode
            if not self._blockers(
                [(self.main, mode), *self._followers(mode, None, automatic=True)]
            )
        ]

    async def async_arm_anyway(self, by: str | None, source: str | None) -> None:
        """Repeat the request that was just refused, skipping what is in the way."""
        if not (refusal := self.refusal):
            raise ServiceValidationError(
                translation_domain=c.DOMAIN, translation_key="nothing_refused"
            )
        zone, owner = refusal.zone, refusal.owner
        needs_code = bool(self.options[c.CONF_CODES]) and (
            self.options[c.CONF_CODE_TO_ARM] or zone.engine.state is not State.DISARMED
        )
        # The PIN entered with the refused request counts, but only for its user.
        if needs_code and (
            owner is None or source != refusal.source or not self._allowed(owner, zone)
        ):
            raise ServiceValidationError(
                translation_domain=c.DOMAIN, translation_key="missing_code"
            )
        self._arm(zone, refusal.mode, force=True, by=owner or by, owner=owner)

    @callback
    def _refuse(self, refusal: Refusal) -> None:
        self._forget_refusal()
        self._refusal = refusal

        @callback
        def expire(_: datetime) -> None:
            self._refusal_timer = None
            self._forget_refusal()
            self._publish()

        self._refusal_timer = async_call_later(self.hass, REFUSAL_TIME, expire)
        self._publish()

    @callback
    def _forget_refusal(self) -> None:
        self._refusal = None
        if self._refusal_timer:
            self._refusal_timer()
            self._refusal_timer = None

    def _followers(
        self, mode: Mode, owner: str | None, automatic: bool
    ) -> list[tuple[Zone, Mode]]:
        """Return the zones that change along with the house, and to what."""
        plan = []
        for zone in self.zones[1:]:
            target = zone.target(mode)
            engine = zone.engine
            if target is None or engine.is_set(target):
                continue
            if engine.state in (State.PENDING, State.TRIGGERED):
                continue  # busy with a break-in, and armed again afterwards
            if (
                engine.state is not State.DISARMED
                and not automatic
                and not self._allowed(owner, zone)
            ):
                # Changing an armed zone takes a code that works there. Even a
                # stronger mode would open it up for the length of an exit delay.
                continue
            plan.append((zone, target))
        return plan

    @callback
    def _arm(
        self,
        zone: Zone,
        mode: Mode,
        *,
        force: bool,
        by: str | None,
        owner: str | None = None,
        automatic: bool = False,
        source: str | None = None,
    ) -> None:
        plan = [(zone, mode)]
        if zone.is_main and not zone.engine.is_set(mode):
            plan += self._followers(mode, owner, automatic)
        force = force or self.options[c.CONF_OPEN_POLICY] == c.POLICY_BYPASS
        if zone.engine.state in (State.PENDING, State.TRIGGERED):
            raise ServiceValidationError(
                translation_domain=c.DOMAIN, translation_key="alarm_active"
            )
        # Check every zone before arming any, so a refusal changes nothing.
        if not force and (details := self._blockers(plan)):
            if not automatic:
                self._refuse(Refusal(zone, mode, tuple(plan), owner, source))
                if source is None:
                    # An automation asked, so nobody is there to read the error.
                    self._tell_refused([(zone, mode)], plan)
            raise ServiceValidationError(
                translation_domain=c.DOMAIN,
                translation_key="not_ready",
                translation_placeholders={"details": details},
            )
        now = _now()
        events = [(zone, e) for e in zone.engine.arm(mode, now, force=True, by=by)]
        for other, target in plan[1:]:
            # Nobody is inside a zone that is fully armed, so there is no one to
            # give time to leave.
            engine = other.engine
            empty = engine.state is State.ARMED and engine.mode in UNOCCUPIED
            events += [
                (other, e)
                for e in other.engine.arm(
                    target,
                    now,
                    force=True,
                    # One notification about people leaving is enough.
                    by=None if by == "presence" else by,
                    exit_delay=not (empty and target in UNOCCUPIED),
                )
                # Every zone starting its exit delay would flood the history.
                if e.kind is not Kind.ARMING
            ]
        self._process(events)

    def _blockers(self, plan: Iterable[tuple[Zone, Mode]]) -> str:
        """Describe the sensors that stand in the way of arming."""
        parts = []
        for zone, mode in plan:
            if zone.engine.is_set(mode):
                continue
            open_, offline = zone.engine.blockers(mode)
            where = "" if zone.is_main else f"{zone.name}: "
            for found, what in ((open_, "open"), (offline, "offline")):
                if found:
                    be = "is" if len(found) == 1 else "are"
                    parts.append(f"{where}{self.names(found)} {be} {what}.")
        return " ".join(parts)

    async def async_disarm(
        self,
        code: str | None,
        by: str | None = None,
        zone: Zone | None = None,
        source: str | None = None,
    ) -> None:
        """Disarm on someone's request."""
        zone = zone or self.main
        owner = await self.async_check_code(code, zone, source)
        zones = [zone]
        if zone.is_main:
            zones += [
                other
                for other in self.zones[1:]
                if other.follow[c.CONF_WHEN_DISARMED] == c.DISARM
                and self._allowed(owner, other)
            ]
        by = owner or by
        self._process([(z, e) for z in zones for e in z.engine.disarm(by)])

    @callback
    def async_panic(self, by: str | None = None, zone: Zone | None = None) -> None:
        """Sound the alarm on request."""
        zone = zone or self.main
        if zone.engine.state is State.TRIGGERED and self.silenced:
            # Already an alarm, but a quiet one. Make it heard again.
            self._process([(zone, Event(Kind.TRIGGERED, by=by))])
            return
        self._process([(zone, e) for e in zone.engine.panic(_now(), by)])

    # ---- buttons on phone alerts -----------------------------------------

    @callback
    def async_silence(self, zone: Zone, by: str) -> None:
        """Stop the noise. The alarm itself goes on until it is disarmed."""
        if self.silenced or not self.sounding:
            return
        self.silenced = True
        by = MARKUP.sub(" ", by)
        self._record("silenced", f"Silenced by {by}", zone=zone)
        self.responder.silenced(
            [z for z in self.zones if z.engine.state is State.TRIGGERED], by
        )
        self._changed()

    def _needs_code(self, zones: Iterable[Zone]) -> bool:
        """Return whether arming takes a PIN, which a button cannot ask for."""
        return bool(self.options[c.CONF_CODES]) and (
            self.options[c.CONF_CODE_TO_ARM]
            or any(zone.engine.state is not State.DISARMED for zone in zones)
        )

    @callback
    def async_arm_targets(
        self, targets: list[tuple[Zone, Mode]], accepted: Iterable[str], by: str
    ) -> None:
        """Arm zones from an alert, skipping only the sensors it named."""
        targets = [t for t in targets if t[0].engine.state is State.DISARMED]
        if not targets:
            return  # somebody was faster
        if self._needs_code(zone for zone, _ in targets):
            raise ServiceValidationError(
                translation_domain=c.DOMAIN, translation_key="missing_code"
            )
        plan = self._full_plan(targets)
        bypass = self.options[c.CONF_OPEN_POLICY] == c.POLICY_BYPASS
        if not bypass and set(self._blocking(plan)) - set(accepted):
            self._tell_refused(targets, plan)
            return
        for zone, mode in targets:
            # Arming the house may have taken this zone along.
            if zone.engine.state is State.DISARMED:
                self._arm(zone, mode, force=True, by=by)
        self.responder.armed([zone for zone, _ in targets])

    def _full_plan(self, targets: list[tuple[Zone, Mode]]) -> list[tuple[Zone, Mode]]:
        """Return the zones to arm, with any that follow the house."""
        plan = list(targets)
        for zone, mode in targets:
            if zone.is_main:
                named = {z.id for z, _ in targets}
                followers = self._followers(mode, None, automatic=False)
                plan += [(z, m) for z, m in followers if z.id not in named]
        return plan

    @callback
    def _tell_refused(
        self, targets: list[tuple[Zone, Mode]], plan: list[tuple[Zone, Mode]]
    ) -> None:
        """Say on the phones why it did not arm, with a way to do it anyway."""
        buttons = self._arm_button(targets, "Arm anyway", self._blocking(plan))
        self.responder.notice(
            "Not armed", self._blockers(plan), level="high", buttons=buttons
        )
        self._changed()

    async def async_change_test_mode(
        self, on: bool, code: str | None = None, source: str | None = None
    ) -> None:
        """Switch test mode on someone's request.

        Test mode silences the whole alarm, so turning it on takes a PIN that
        works everywhere, if there are any PINs.
        """
        if not on and self.test_mode and not self.can_alert:
            raise ServiceValidationError(
                translation_domain=c.DOMAIN, translation_key="no_outputs"
            )
        if on and not self.test_mode and self.options[c.CONF_CODES]:
            if not code:
                raise ServiceValidationError(
                    translation_domain=c.DOMAIN, translation_key="test_mode_code"
                )
            owner = await self.async_check_code(code, self.main, source)
            for zone in self.zones:
                if not self._allowed(owner, zone):
                    raise ServiceValidationError(
                        translation_domain=c.DOMAIN,
                        translation_key="wrong_zone",
                        translation_placeholders={"zone": zone.name},
                    )
        self.async_set_test_mode(on)

    @callback
    def async_set_test_mode(self, on: bool) -> None:
        """Switch test mode. Only while disarmed, so it cannot dodge the PIN."""
        if not self.disarmed:
            raise ServiceValidationError(
                translation_domain=c.DOMAIN, translation_key="disarm_first"
            )
        self.test_mode = on
        self._record("test_mode", "Test mode on" if on else "Test mode off")
        if not on:
            for zone in self.zones:
                self.responder.privacy(zone, True)
        self._changed()

    # ---- outputs ---------------------------------------------------------

    @callback
    def _changed(self) -> None:
        self.async_schedule_save()
        self._publish()

    @callback
    def _record(
        self,
        kind: str,
        message: str,
        entity_id: str | None = None,
        zone: Zone | None = None,
    ) -> None:
        item = {
            "time": dt_util.utcnow().isoformat(),
            "kind": kind,
            "message": message,
            "entity_id": entity_id,
            "zone": zone.name if zone and self.split else None,
            "test_mode": self.test_mode,
        }
        self.log = [item, *self.log][:LOG_SIZE]
        self.hass.bus.async_fire(c.EVENT, item)

    @callback
    def note(self, kind: str, message: str) -> None:
        """Log something that is not about a sensor."""
        self._record(kind, message)
        self._changed()

    def _describe(self, zone: Zone, event: Event) -> str:
        name = self.name(event.entity_id)
        mode = f"{zone.engine.mode}" if zone.engine.mode else ""
        where = f"{zone.name}: " if self.split else ""
        inside = f" in {zone.name}" if self.split else ""
        by = f" by {event.by}" if event.by else ""
        by = MARKUP.sub(" ", by)
        names = self.names(event.skipped)
        skipped = f"; not protected: {names}" if names else ""
        return {
            Kind.ARMING: f"{where}Arming ({mode}){by}",
            Kind.ARMED: f"{where}Armed ({mode}){by}{skipped}",
            Kind.REARMED: f"{where}Alarm timed out, armed again ({mode}){skipped}",
            Kind.DISARMED: f"{where}Disarmed{by}",
            Kind.PENDING: f"{where}{name} opened, entry delay started",
            Kind.TRIGGERED: f"Alarm{inside}: {name}{by}",
            Kind.ACTIVITY: f"{name} during alarm",
            Kind.UNCONFIRMED: f"{name}: movement, not confirmed yet",
            Kind.LATE_OPEN: f"{name} came back online open and is not protected",
            Kind.HAZARD: f"{name} detected a hazard",
            Kind.HAZARD_CLEAR: f"{name} is clear",
            Kind.VEHICLE: f"{name} changed while armed",
        }[event.kind]

    @callback
    def _process(self, events: list[tuple[Zone, Event]]) -> None:
        for zone, event in events:
            message = self._describe(zone, event)
            _LOGGER.info("%s", message)
            self._record(event.kind, message, event.entity_id, zone)
            if event.kind in SETTLED:
                self._forget_refusal()
            if event.kind in ALARM_EDGES:
                # Silence is for one alarm only.
                self.buttons.end_silence(zone)
                self.silenced = (
                    self.silenced and self.sounding and event.kind is not Kind.TRIGGERED
                )
            if event.kind is Kind.UNCONFIRMED and self._repeated(event.entity_id):
                continue
            self.responder.handle(zone, event, message)
            if event.kind is Kind.TRIGGERED:
                zone.trips += 1
                zone.session_files = []
            if event.kind in (Kind.DISARMED, Kind.REARMED):
                zone.moment = None
            if event.kind is Kind.DISARMED:
                self._end_session(zone)
            elif event.kind in CAPTURE_ON:
                self._capture(zone, event, message)
        self._schedule()
        if events:
            self._apply_privacy(events)
            self._changed()
        else:
            self._publish()

    def _repeated(self, entity_id: str | None) -> bool:
        """Return whether we just told people about this sensor's movement."""
        now, key = _now(), entity_id or ""
        if now - self._last_movement.get(key, 0) < MOVEMENT_GAP:
            return True
        self._last_movement[key] = now
        return False

    @callback
    def _capture(self, zone: Zone, event: Event, message: str) -> None:
        """Take pictures without holding up the alert."""
        if self.test_mode or not self.options[c.CONF_CAMERAS]:
            return
        now = _now()
        if event.kind is Kind.ACTIVITY and now - self._last_capture < CAPTURE_GAP:
            return
        self._last_capture = now
        trips = zone.trips
        if event.kind is not Kind.UNCONFIRMED:
            zone.moment = zone.moment or uuid.uuid4().hex
        about: Moment = {
            "id": zone.moment or uuid.uuid4().hex,
            "time": dt_util.utcnow().isoformat(),
            "kind": event.kind.value,
            "message": message,
            "zone": zone.name if self.split else None,
            "files": [],
        }

        async def run() -> None:
            files = await self.evidence.async_capture(event.entity_id)
            if not files:
                return
            if event.kind is not Kind.PENDING:
                self.responder.evidence(zone, event, message, files[0])
            elif zone.trips != trips:
                pass  # it became an alarm, so these are evidence: keep them
            elif zone.engine.state is State.PENDING:
                zone.session_files += files
            else:
                # Someone came home and disarmed while the camera was busy.
                await self.evidence.async_delete(files)
                return
            await self.evidence.async_add({**about, "files": files})
            self._changed()

        self.entry.async_create_background_task(self.hass, run(), "kiai_capture")

    @callback
    def _end_session(self, zone: Zone) -> None:
        files, zone.session_files = zone.session_files, []
        if files:
            # An ordinary homecoming: do not keep pictures of the household.
            self.hass.async_create_task(self._delete_pictures(files))

    async def _delete_pictures(self, files: list[str]) -> None:
        await self.evidence.async_delete(files)
        self._publish()

    @callback
    def _apply_privacy(self, events: list[tuple[Zone, Event]]) -> None:
        changed = {
            zone.id
            for zone, event in events
            if event.kind in (Kind.ARMED, Kind.REARMED, Kind.DISARMED, Kind.TRIGGERED)
        }
        for zone in self.zones:
            if zone.id in changed:
                self.responder.privacy(zone, not zone.watching)

    # ---- timers ----------------------------------------------------------

    @callback
    def _cancel_timer(self) -> None:
        if self._timer:
            self._timer()
            self._timer = None

    @callback
    def _schedule(self) -> None:
        self._cancel_timer()
        if deadlines := [
            z.engine.deadline for z in self.zones if z.engine.deadline is not None
        ]:
            self._due = min(deadlines)
            self._timer = async_track_point_in_utc_time(
                self.hass, self._tick, dt_util.utc_from_timestamp(self._due)
            )

    # ---- presence --------------------------------------------------------

    def _everyone_away(self) -> bool:
        for person in self.options[c.CONF_PERSONS]:
            state = self.hass.states.get(person)
            # A phone we have lost track of might be at home.
            if state is None or state.state in (
                STATE_HOME,
                STATE_UNKNOWN,
                STATE_UNAVAILABLE,
            ):
                return False
        return True

    @callback
    def _cancel_presence(self) -> None:
        if self._presence_timer:
            self._presence_timer()
            self._presence_timer = None

    def _unguarded(self) -> list[tuple[Zone, Mode]]:
        """Return disarmed zones that should be armed when nobody is there."""
        return [
            (zone, target)
            for zone in self.zones
            if zone.engine.state is State.DISARMED
            and (target := Mode.AWAY if zone.is_main else zone.target(Mode.AWAY))
        ]

    @callback
    def _person_changed(self, event: HAEvent[EventStateChangedData]) -> None:
        if (
            self.options[c.CONF_PRESENCE_ACTION] == c.PRESENCE_OFF
            or not self._everyone_away()
        ):
            self._cancel_presence()
            return
        if self._presence_timer or not self._unguarded():
            return
        self._presence_timer = async_call_later(
            self.hass, self.options[c.CONF_PRESENCE_MINUTES] * 60, self._all_left
        )

    def _arm_button(
        self,
        targets: list[tuple[Zone, Mode]],
        title: str,
        accepted: Iterable[str] = (),
    ) -> list[dict[str, Any]]:
        """Return a button for disarmed zones, unless arming them takes a PIN."""
        zones = [zone for zone, _ in targets]
        if self._needs_code(zones) or any(
            zone.engine.state is not State.DISARMED for zone in zones
        ):
            return []
        return [self.buttons.arm(targets, title, accepted)]

    @callback
    def _all_left(self, _: datetime) -> None:
        self._presence_timer = None
        unguarded = self._unguarded()
        if not self._everyone_away() or not unguarded:
            return
        names = ", ".join(zone.name for zone, _ in unguarded)
        if self.options[c.CONF_PRESENCE_ACTION] == c.PRESENCE_REMIND:
            self.responder.notice(
                "Everyone has left",
                f"Not armed: {names}." if self.split else "The alarm is not armed.",
                buttons=self._arm_button(unguarded, "Arm now"),
            )
            self._changed()
            return
        # Someone without a tracked phone may still be inside.
        cutoff = dt_util.utcnow() - timedelta(
            minutes=self.options[c.CONF_PRESENCE_MINUTES]
        )
        for sensor in (s for z, _ in unguarded for s in z.engine.sensors.values()):
            state = self.hass.states.get(sensor.entity_id)
            if (
                sensor.role is Role.INTERIOR
                and state
                and (
                    state.state == STATE_ON
                    or (state.state == STATE_OFF and state.last_changed > cutoff)
                )
            ):
                self.responder.notice(
                    "Alarm not armed",
                    f"Everyone has left, but {state.name} saw recent movement.",
                    buttons=self._arm_button(unguarded, "Arm anyway"),
                )
                self._changed()
                return
        # Arming the house takes most zones with it. Then pick up the rest, such
        # as one that was disarmed on its own.
        for zone, mode in unguarded:
            if zone.engine.state is State.DISARMED:
                self._arm(zone, mode, force=True, by="presence", automatic=True)

    # ---- health ----------------------------------------------------------

    @callback
    def _check_health(self, _: datetime | None = None) -> None:
        now = _now()
        watched = [*self.sensors, *self.options[c.CONF_CAMERAS]]
        watched += self.options[c.CONF_SIRENS]
        limit = self.options[c.CONF_OFFLINE_MINUTES] * 60
        guards = {
            sensor.entity_id
            for zone in self.zones
            for sensor in zone.engine.active(Mode.AWAY)
        }
        offline: dict[str, float] = {}
        for entity_id in watched:
            if entity_id in self.options[c.CONF_OPTIONAL_CAMERAS]:
                continue  # unplugged on purpose some of the time
            state = self.hass.states.get(entity_id)
            if (
                state is None
                or state.state == STATE_UNAVAILABLE
                # These cannot protect anything until they report.
                or (state.state == STATE_UNKNOWN and entity_id in guards)
            ):
                offline[entity_id] = self.offline.get(entity_id, now)
        self.offline = offline
        overdue = {e for e, since in offline.items() if now - since >= limit}

        self.low_battery = self._batteries(watched)
        problems = {f"offline:{e}" for e in overdue}
        problems |= {f"battery:{e}" for e in self.low_battery}
        if new := problems - self._warned:
            lines = []
            if gone := [e for e in overdue if f"offline:{e}" in new]:
                lines.append(f"Offline: {self.names(gone)}")
            if low := [e for e in self.low_battery if f"battery:{e}" in new]:
                lines.append(f"Low battery: {self.names(low)}")
            message = ". ".join(lines)
            self._record("health", message)
            self.async_schedule_save()
            self.responder.notice(
                "Security sensor problem",
                message,
                level="normal" if self.disarmed else "high",
            )
        self._warned = problems
        self._publish()

    def _batteries(self, watched: list[str]) -> dict[str, float]:
        registry = er.async_get(self.hass)
        devices = dr.async_get(self.hass)
        found: dict[str, float] = {}
        seen: set[str] = set()
        for entity_id in watched:
            entity = registry.async_get(entity_id)
            if not entity or not entity.device_id or entity.device_id in seen:
                continue
            seen.add(entity.device_id)
            if devices.async_get(entity.device_id) is None:
                continue
            for other in er.async_entries_for_device(registry, entity.device_id):
                state = self.hass.states.get(other.entity_id)
                if (
                    state is None
                    or other.domain != "sensor"
                    or state.attributes.get("device_class") != "battery"
                ):
                    continue
                try:
                    level = float(state.state)
                except ValueError:
                    continue
                if level <= self.options[c.CONF_LOW_BATTERY]:
                    found[entity_id] = level
        return found

    async def async_forget(self) -> None:
        """Delete saved state when the integration is removed."""
        await self._store.async_remove()
        await self.outage.async_forget()
        await self.evidence.async_forget()
