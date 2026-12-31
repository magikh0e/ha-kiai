"""Connects the alarm engine to Home Assistant."""

from __future__ import annotations

import logging
from collections.abc import Callable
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
    NotReadyError,
    Role,
    Settings,
    State,
    Status,
    WrongStateError,
    Zone,
)
from .evidence import Evidence
from .responder import Responder

_LOGGER = logging.getLogger(__name__)

LOG_SIZE = 50
CAPTURE_ON = frozenset({Kind.PENDING, Kind.TRIGGERED, Kind.UNCONFIRMED, Kind.ACTIVITY})
CAPTURE_GAP = 20  # seconds between capture bursts while an alarm is sounding

type KiaiConfigEntry = ConfigEntry[Hub]


def _now() -> float:
    return dt_util.utcnow().timestamp()


def _status(value: str | None) -> Status:
    if value == STATE_ON:
        return Status.OPEN
    if value == STATE_OFF:
        return Status.CLOSED
    return Status.UNKNOWN


class Hub:
    """Owns the engine, its timers, and everything that reacts to it."""

    def __init__(self, hass: HomeAssistant, entry: KiaiConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.options: dict[str, Any] = {**c.DEFAULTS, **entry.options}
        self.engine = Engine(self._zones(), self._settings())
        self.evidence = Evidence(hass, self.options)
        self.responder = Responder(hass, self)
        self.test_mode = True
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
        self._listeners: set[CALLBACK_TYPE] = set()
        self._unsubs: list[CALLBACK_TYPE] = []
        self._timer: CALLBACK_TYPE | None = None
        self._presence_timer: CALLBACK_TYPE | None = None
        self._warned: set[str] = set()
        self._session_files: list[str] = []
        self._last_capture = 0.0
        self._trips = 0

    # ---- setup -----------------------------------------------------------

    def _zones(self) -> list[Zone]:
        registry = er.async_get(self.hass)
        zones = []
        for role, key in c.CONF_ROLES.items():
            for entity_id in self.options[key]:
                entity = registry.async_get(entity_id)
                group = (entity.device_id if entity else None) or entity_id
                zones.append(Zone(entity_id, role, group))
        return zones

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
        was_triggered = False
        if stored:
            self.test_mode = stored.get("test_mode", True)
            self.log = stored.get("log", [])
            self._session_files = stored.get("session_files", [])
            try:
                self.engine.load(stored["engine"])
            except KeyError, ValueError, TypeError:
                _LOGGER.exception("Could not restore the alarm state; it is disarmed")
            was_triggered = self.engine.state is State.TRIGGERED

        now = _now()
        events: list[Event] = []
        # Read sensors before acting on a deadline that passed while Home
        # Assistant was down, so arming can see which doors are open.
        for entity_id in self.engine.zones:
            if state := self.hass.states.get(entity_id):
                # `update` settles deadlines first, so hold this one back.
                deadline, self.engine.deadline = self.engine.deadline, None
                events += self.engine.update(entity_id, _status(state.state), now)
                self.engine.deadline = self.engine.deadline or deadline
        events += self.engine.tick(now)

        if self.engine.zones:
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, list(self.engine.zones), self._sensor_changed
                )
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
        await self.evidence.async_cleanup()
        self._check_health()

        if was_triggered and not any(e.kind is Kind.TRIGGERED for e in events):
            # Sirens and speakers may not be loaded yet during startup.
            self._unsubs.append(async_at_started(self.hass, self._resume))
        self._process(events)

    @callback
    def _resume(self, _: HomeAssistant) -> None:
        if self.engine.state is State.TRIGGERED:
            # Restarted mid-alarm: carry on sounding.
            self.responder.alarm_started()
        else:
            # It timed out while we were down; a siren may still be on.
            self.responder.alarm_stopped(force=True)

    async def async_stop(self) -> None:
        """Stop watching. Silences outputs; a restored alarm restarts them."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._cancel_timer()
        self._cancel_presence()
        await self.responder.async_shutdown()
        await self._store.async_save(self._dump())

    def _dump(self) -> dict[str, Any]:
        return {
            "engine": self.engine.dump(),
            "test_mode": self.test_mode,
            "log": self.log,
            "session_files": self._session_files,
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
        return state.name if state else entity_id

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
        self._process(
            self.engine.update(
                event.data["entity_id"], _status(new.state if new else None), _now()
            )
        )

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
        self._process(self.engine.tick(max(_now(), self.engine.deadline or 0)))

    async def async_check_code(self, code: str | None) -> str | None:
        """Return the owner of a code, or raise if it is wrong."""
        codes = self.options[c.CONF_CODES]
        if not codes:
            return None
        if self._lockout.locked(_now()):
            raise ServiceValidationError(
                translation_domain=c.DOMAIN, translation_key="locked_out"
            )
        owner = None
        if code:
            owner = await self.hass.async_add_executor_job(match_code, codes, code)
        if owner is None:
            # An empty code is a missing entry, not a guess.
            if code and self._lockout.failed(_now()):
                self._record("lockout", "Too many wrong codes")
                self.responder.lockout()
            raise ServiceValidationError(
                translation_domain=c.DOMAIN, translation_key="wrong_code"
            )
        self._lockout.succeeded()
        return owner

    async def async_arm(
        self,
        mode: Mode,
        code: str | None = None,
        *,
        force: bool = False,
        by: str | None = None,
    ) -> None:
        """Arm on someone's request."""
        # Moving between armed modes can lower protection, so it needs a code.
        if self.options[c.CONF_CODE_TO_ARM] or self.engine.state is not State.DISARMED:
            by = await self.async_check_code(code) or by
        self._arm(mode, force=force, by=by)

    @callback
    def _arm(self, mode: Mode, *, force: bool, by: str | None) -> None:
        force = force or self.options[c.CONF_OPEN_POLICY] == c.POLICY_BYPASS
        try:
            events = self.engine.arm(mode, _now(), force=force, by=by)
        except NotReadyError as err:
            parts = []
            if err.open:
                parts.append(f"open: {self.names(err.open)}")
            if err.offline:
                parts.append(f"offline: {self.names(err.offline)}")
            raise ServiceValidationError(
                translation_domain=c.DOMAIN,
                translation_key="not_ready",
                translation_placeholders={"details": "; ".join(parts)},
            ) from err
        except WrongStateError as err:
            raise ServiceValidationError(
                translation_domain=c.DOMAIN, translation_key="alarm_active"
            ) from err
        self._process(events)

    async def async_disarm(self, code: str | None, by: str | None = None) -> None:
        """Disarm on someone's request."""
        by = await self.async_check_code(code) or by
        self._process(self.engine.disarm(by))

    @callback
    def async_panic(self, by: str | None = None) -> None:
        """Sound the alarm on request."""
        self._process(self.engine.panic(_now(), by))

    @callback
    def async_set_test_mode(self, on: bool) -> None:
        """Switch test mode. Only while disarmed, so it cannot dodge the PIN."""
        if self.engine.state is not State.DISARMED:
            raise ServiceValidationError(
                translation_domain=c.DOMAIN, translation_key="disarm_first"
            )
        self.test_mode = on
        self._record("test_mode", "Test mode on" if on else "Test mode off")
        if not on:
            self.responder.privacy(True)
        self._changed()

    # ---- outputs ---------------------------------------------------------

    @callback
    def _changed(self) -> None:
        self.hass.async_create_task(self._store.async_save(self._dump()))
        self._publish()

    @callback
    def _record(self, kind: str, message: str, entity_id: str | None = None) -> None:
        item = {
            "time": dt_util.utcnow().isoformat(),
            "kind": kind,
            "message": message,
            "entity_id": entity_id,
            "test_mode": self.test_mode,
        }
        self.log = [item, *self.log][:LOG_SIZE]
        self.hass.bus.async_fire(c.EVENT, item)

    def _describe(self, event: Event) -> str:
        name = self.name(event.entity_id)
        mode = f"{self.engine.mode}" if self.engine.mode else ""
        by = f" by {event.by}" if event.by else ""
        skipped = f"; not protected: {self.names(event.zones)}" if event.zones else ""
        return {
            Kind.ARMING: f"Arming ({mode}){by}",
            Kind.ARMED: f"Armed ({mode}){by}{skipped}",
            Kind.REARMED: f"Alarm timed out, armed again ({mode}){skipped}",
            Kind.DISARMED: f"Disarmed{by}",
            Kind.PENDING: f"{name} opened, entry delay started",
            Kind.TRIGGERED: f"Alarm: {name}{by}",
            Kind.ACTIVITY: f"{name} during alarm",
            Kind.UNCONFIRMED: f"{name}: movement, not confirmed yet",
            Kind.LATE_OPEN: f"{name} came back online open and is not protected",
            Kind.HAZARD: f"{name} detected a hazard",
            Kind.HAZARD_CLEAR: f"{name} is clear",
            Kind.VEHICLE: f"{name} changed while armed",
        }[event.kind]

    @callback
    def _process(self, events: list[Event]) -> None:
        for event in events:
            message = self._describe(event)
            _LOGGER.info("%s", message)
            self._record(event.kind, message, event.entity_id)
            self.responder.handle(event, message)
            if event.kind is Kind.TRIGGERED:
                self._trips += 1
                self._session_files = []
            if event.kind is Kind.DISARMED:
                self._end_session()
            elif event.kind in CAPTURE_ON:
                self._capture(event, message)
        self._schedule()
        if events:
            self._apply_privacy(events)
            self._changed()
        else:
            self._publish()

    @callback
    def _capture(self, event: Event, message: str) -> None:
        """Take pictures without holding up the alert."""
        if self.test_mode or not self.options[c.CONF_CAMERAS]:
            return
        now = _now()
        if event.kind is Kind.ACTIVITY and now - self._last_capture < CAPTURE_GAP:
            return
        self._last_capture = now
        trips = self._trips

        async def run() -> None:
            files = await self.evidence.async_capture(event.entity_id)
            if not files:
                return
            if event.kind is not Kind.PENDING:
                self.responder.evidence(event, message, files[0])
            elif self._trips != trips:
                pass  # it became an alarm, so these are evidence: keep them
            elif self.engine.state is State.PENDING:
                self._session_files += files
                self._changed()
            else:
                # Someone came home and disarmed while the camera was busy.
                await self.evidence.async_delete(files)

        self.entry.async_create_background_task(self.hass, run(), "kiai_capture")

    @callback
    def _end_session(self) -> None:
        files, self._session_files = self._session_files, []
        if files:
            # An ordinary homecoming: do not keep pictures of the household.
            self.hass.async_create_task(self.evidence.async_delete(files))

    @callback
    def _apply_privacy(self, events: list[Event]) -> None:
        if not any(
            e.kind in (Kind.ARMED, Kind.REARMED, Kind.DISARMED, Kind.TRIGGERED)
            for e in events
        ):
            return
        watching = self.engine.state is State.TRIGGERED or (
            self.engine.state in (State.ARMED, State.PENDING)
            and self.engine.mode in UNOCCUPIED
        )
        self.responder.privacy(not watching)

    # ---- timers ----------------------------------------------------------

    @callback
    def _cancel_timer(self) -> None:
        if self._timer:
            self._timer()
            self._timer = None

    @callback
    def _schedule(self) -> None:
        self._cancel_timer()
        if self.engine.deadline is not None:
            self._timer = async_track_point_in_utc_time(
                self.hass,
                self._tick,
                dt_util.utc_from_timestamp(self.engine.deadline),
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

    @callback
    def _person_changed(self, event: HAEvent[EventStateChangedData]) -> None:
        if (
            self.options[c.CONF_PRESENCE_ACTION] == c.PRESENCE_OFF
            or not self._everyone_away()
        ):
            self._cancel_presence()
            return
        if self._presence_timer or self.engine.state is not State.DISARMED:
            return
        self._presence_timer = async_call_later(
            self.hass, self.options[c.CONF_PRESENCE_MINUTES] * 60, self._all_left
        )

    @callback
    def _all_left(self, _: datetime) -> None:
        self._presence_timer = None
        if not self._everyone_away() or self.engine.state is not State.DISARMED:
            return
        if self.options[c.CONF_PRESENCE_ACTION] == c.PRESENCE_REMIND:
            self.responder.notice("Everyone has left", "The alarm is not armed.")
            return
        # Someone without a tracked phone may still be inside.
        cutoff = dt_util.utcnow() - timedelta(
            minutes=self.options[c.CONF_PRESENCE_MINUTES]
        )
        for zone in self.engine.zones.values():
            state = self.hass.states.get(zone.entity_id)
            if (
                zone.role is Role.INTERIOR
                and state
                and (
                    state.state == STATE_ON
                    or (state.state == STATE_OFF and state.last_changed > cutoff)
                )
            ):
                self.responder.notice(
                    "Alarm not armed",
                    f"Everyone has left, but {state.name} saw recent movement.",
                )
                return
        self._arm(Mode.AWAY, force=True, by="presence")

    # ---- health ----------------------------------------------------------

    @callback
    def _check_health(self, _: datetime | None = None) -> None:
        now = _now()
        watched = [*self.engine.zones, *self.options[c.CONF_CAMERAS]]
        watched += self.options[c.CONF_SIRENS]
        limit = self.options[c.CONF_OFFLINE_MINUTES] * 60
        offline: dict[str, float] = {}
        for entity_id in watched:
            if entity_id in self.options[c.CONF_OPTIONAL_CAMERAS]:
                continue  # unplugged on purpose some of the time
            state = self.hass.states.get(entity_id)
            if state is None or state.state == STATE_UNAVAILABLE:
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
            self.responder.notice("Security sensor problem", message)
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
