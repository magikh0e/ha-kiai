"""The alarm state machine.

Pure Python with no Home Assistant imports, so every rule can be tested with
plain numbers for time. The hub feeds it sensor changes and clock ticks, and
acts on the events it returns.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class State(StrEnum):
    """Alarm states. Values match Home Assistant's alarm panel states."""

    DISARMED = "disarmed"
    ARMING = "arming"
    ARMED = "armed"
    PENDING = "pending"
    TRIGGERED = "triggered"


class Mode(StrEnum):
    """Ways the alarm can be armed."""

    HOME = "home"
    NIGHT = "night"
    AWAY = "away"
    VACATION = "vacation"


class Role(StrEnum):
    """What a sensor means to the alarm."""

    ENTRY = "entry"  # a door you come in through: starts the entry delay
    PERIMETER = "perimeter"  # never a normal way in: instant alarm
    INTERIOR = "interior"  # only watched when nobody should be inside
    HAZARD = "hazard"  # leak, smoke, gas: watched all the time
    VEHICLE = "vehicle"  # alert only, never sounds the alarm


class Status(StrEnum):
    """Last known condition of a sensor."""

    OPEN = "open"
    CLOSED = "closed"
    UNKNOWN = "unknown"


class Kind(StrEnum):
    """Events the engine reports."""

    ARMING = "arming"
    ARMED = "armed"
    REARMED = "rearmed"
    DISARMED = "disarmed"
    PENDING = "pending"
    TRIGGERED = "triggered"
    ACTIVITY = "activity"
    UNCONFIRMED = "unconfirmed"
    LATE_OPEN = "late_open"
    HAZARD = "hazard"
    HAZARD_CLEAR = "hazard_clear"
    VEHICLE = "vehicle"


UNOCCUPIED = frozenset({Mode.AWAY, Mode.VACATION})
SHELL = frozenset({Role.ENTRY, Role.PERIMETER})


@dataclass(frozen=True, slots=True)
class Sensor:
    """One sensor.

    `group` identifies the physical device. One device often exposes several
    entities (motion plus occupancy); those must not confirm each other.
    """

    entity_id: str
    role: Role
    group: str


@dataclass(frozen=True, slots=True)
class Event:
    """Something the rest of the integration should know about."""

    kind: Kind
    entity_id: str | None = None
    by: str | None = None
    skipped: tuple[str, ...] = ()
    previous: State | None = None


@dataclass(frozen=True, slots=True)
class Settings:
    """Timings, in seconds."""

    exit_delay: float = 30
    entry_delay: Mapping[Mode, float] = field(
        default_factory=lambda: {
            Mode.HOME: 0,
            Mode.NIGHT: 20,
            Mode.AWAY: 20,
            Mode.VACATION: 20,
        }
    )
    trigger_time: float = 300
    confirm_motion: bool = True
    confirm_window: float = 120


class NotReadyError(Exception):
    """Arming was refused because sensors are open or offline."""

    def __init__(self, open_: tuple[str, ...], offline: tuple[str, ...]) -> None:
        super().__init__("sensors not ready")
        self.open = open_
        self.offline = offline


class WrongStateError(Exception):
    """The request makes no sense in the current state."""


class Engine:
    """Alarm state machine driven by sensor updates and `tick`."""

    def __init__(self, sensors: Iterable[Sensor], settings: Settings) -> None:
        self.sensors = {sensor.entity_id: sensor for sensor in sensors}
        self.settings = settings
        self.status = dict.fromkeys(self.sensors, Status.UNKNOWN)
        self.state = State.DISARMED
        self.mode: Mode | None = None
        self.deadline: float | None = None
        self.changed_by: str | None = None
        self.triggered_by: str | None = None
        # Sensors seen closed since arming. Only these can trip the alarm, so a
        # door that was already open is skipped until it has been closed once.
        self.secured: set[str] = set()
        self._motion: dict[str, float] = {}

    # ---- queries ---------------------------------------------------------

    def active(self, mode: Mode | None = None) -> list[Sensor]:
        """Return the sensors that can trip the alarm in a mode."""
        mode = mode or self.mode
        if mode is None:
            return []
        roles = SHELL | {Role.INTERIOR} if mode in UNOCCUPIED else SHELL
        return [sensor for sensor in self.sensors.values() if sensor.role in roles]

    @property
    def bypassed(self) -> tuple[str, ...]:
        """Doors and windows that are not protected right now."""
        if self.state is State.DISARMED or self.mode is None:
            return ()
        if self.state is State.ARMING:
            open_, offline = self.blockers(self.mode)
            return open_ + tuple(
                e for e in offline if self.sensors[e].role is not Role.INTERIOR
            )
        return tuple(
            z.entity_id
            for z in self.active()
            if z.role in SHELL and z.entity_id not in self.secured
        )

    def blockers(self, mode: Mode) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Return (open, offline) sensors that stand in the way of arming."""
        leaving = self._exit_delay(mode) > 0
        open_, offline = [], []
        for sensor in self.active(mode):
            status = self.status[sensor.entity_id]
            if status is Status.UNKNOWN:
                offline.append(sensor.entity_id)
            elif (
                status is Status.OPEN
                and sensor.role in SHELL
                # The door you are about to walk out of may be open.
                and not (leaving and sensor.role is Role.ENTRY)
            ):
                open_.append(sensor.entity_id)
        return tuple(open_), tuple(offline)

    def is_set(self, mode: Mode) -> bool:
        """Return whether arming in this mode would change nothing."""
        return self.mode is mode and self.state in (State.ARMED, State.ARMING)

    @property
    def hazards(self) -> tuple[str, ...]:
        """Hazard sensors that are currently active."""
        return tuple(
            z.entity_id
            for z in self.sensors.values()
            if z.role is Role.HAZARD and self.status[z.entity_id] is Status.OPEN
        )

    def _exit_delay(self, mode: Mode) -> float:
        return self.settings.exit_delay if mode in UNOCCUPIED else 0

    # ---- commands --------------------------------------------------------

    def arm(
        self,
        mode: Mode,
        now: float,
        *,
        force: bool = False,
        by: str | None = None,
        exit_delay: bool = True,
    ) -> list[Event]:
        """Arm, starting the exit delay when the mode has one."""
        if self.state in (State.PENDING, State.TRIGGERED):
            raise WrongStateError
        if self.is_set(mode):
            return []
        if not force:
            open_, offline = self.blockers(mode)
            if open_ or offline:
                raise NotReadyError(open_, offline)
        self.mode = mode
        self.changed_by = by
        self.triggered_by = None
        self._motion.clear()
        self.secured.clear()
        if exit_delay and (delay := self._exit_delay(mode)):
            self.state = State.ARMING
            self.deadline = now + delay
            return [Event(Kind.ARMING, by=by)]
        return [self._finish_arming(Kind.ARMED)]

    def disarm(self, by: str | None = None) -> list[Event]:
        """Disarm from any state."""
        if self.state is State.DISARMED:
            return []
        previous = self.state
        self.state = State.DISARMED
        self.mode = None
        self.deadline = None
        self.changed_by = by
        self.secured.clear()
        self._motion.clear()
        return [Event(Kind.DISARMED, by=by, previous=previous)]

    def panic(self, now: float, by: str | None = None) -> list[Event]:
        """Sound the alarm now, whatever the state."""
        if self.state is State.TRIGGERED:
            return []
        return [self._trigger(None, now, by)]

    def update(self, entity_id: str, status: Status, now: float) -> list[Event]:
        """Take a sensor reading."""
        sensor = self.sensors.get(entity_id)
        if sensor is None:
            return []
        # Settle anything that was already due before judging this reading.
        events = self.tick(now)
        before = self.status[entity_id]
        self.status[entity_id] = status
        if status is before:
            return events

        if sensor.role is Role.HAZARD:
            if status is Status.OPEN:
                events.append(Event(Kind.HAZARD, entity_id))
            elif status is Status.CLOSED and before is Status.OPEN:
                events.append(Event(Kind.HAZARD_CLEAR, entity_id))
            return events

        if self.state in (State.DISARMED, State.ARMING):
            return events

        if sensor.role is Role.VEHICLE:
            # Cloud-polled cars drop out often; only a real change counts.
            if status is Status.OPEN and before is Status.CLOSED:
                events.append(Event(Kind.VEHICLE, entity_id))
            return events

        if sensor not in self.active():
            return events
        if status is Status.CLOSED:
            self.secured.add(entity_id)
        elif status is Status.OPEN:
            events.extend(self._opened(sensor, before, now))
        return events

    def tick(self, now: float) -> list[Event]:
        """Act on a deadline that has passed."""
        if self.deadline is None or now < self.deadline:
            return []
        if self.state is State.ARMING:
            return [self._finish_arming(Kind.ARMED)]
        if self.state is State.PENDING:
            return [self._trigger(self.triggered_by, now, None)]
        if self.state is State.TRIGGERED:
            if self.mode is None:
                return self.disarm()
            return [self._finish_arming(Kind.REARMED)]
        self.deadline = None
        return []

    # ---- internals -------------------------------------------------------

    def _finish_arming(self, kind: Kind) -> Event:
        self.state = State.ARMED
        self.deadline = None
        self._motion.clear()
        self.secured = {
            z.entity_id
            for z in self.active()
            if self.status[z.entity_id] is Status.CLOSED
        }
        return Event(kind, by=self.changed_by, skipped=self.bypassed)

    def _trigger(self, entity_id: str | None, now: float, by: str | None) -> Event:
        previous = self.state
        # Panic while leaving keeps the mode, so the alarm arms again when it
        # times out. Ending disarmed would be a way around the PIN.
        self.state = State.TRIGGERED
        self.deadline = now + self.settings.trigger_time
        self.triggered_by = entity_id
        if by:
            self.changed_by = by
        return Event(Kind.TRIGGERED, entity_id, by=by, previous=previous)

    def _opened(self, sensor: Sensor, before: Status, now: float) -> list[Event]:
        entity_id = sensor.entity_id
        if sensor.role is Role.INTERIOR and before is Status.UNKNOWN:
            # A motion sensor reconnecting mid-detection proves nothing.
            return []
        if self.state is State.TRIGGERED:
            return [Event(Kind.ACTIVITY, entity_id)]
        if entity_id not in self.secured:
            if sensor.role in SHELL and before is Status.UNKNOWN:
                return [Event(Kind.LATE_OPEN, entity_id)]
            return []

        if sensor.role is Role.PERIMETER:
            return [self._trigger(entity_id, now, None)]
        if self.state is State.PENDING:
            return []  # walking in towards the keypad
        assert self.mode is not None
        if sensor.role is Role.ENTRY:
            delay = self.settings.entry_delay.get(self.mode, 0)
            if delay <= 0:
                return [self._trigger(entity_id, now, None)]
            self.state = State.PENDING
            self.deadline = now + delay
            self.triggered_by = entity_id
            return [Event(Kind.PENDING, entity_id)]

        # Interior movement.
        if not self.settings.confirm_motion:
            return [self._trigger(entity_id, now, None)]
        cutoff = now - self.settings.confirm_window
        self._motion = {g: t for g, t in self._motion.items() if t >= cutoff}
        others = self._motion.keys() - {sensor.group}
        self._motion[sensor.group] = now
        if others:
            return [self._trigger(entity_id, now, None)]
        return [Event(Kind.UNCONFIRMED, entity_id)]

    # ---- persistence -----------------------------------------------------

    def dump(self) -> dict[str, Any]:
        """Return what must survive a restart."""
        return {
            "state": self.state.value,
            "mode": self.mode.value if self.mode else None,
            "deadline": self.deadline,
            "changed_by": self.changed_by,
            "triggered_by": self.triggered_by,
            "secured": sorted(self.secured),
        }

    def load(self, data: Mapping[str, Any]) -> None:
        """Restore a dump. Call `tick` after feeding current readings."""
        state = State(data["state"])
        mode = Mode(data["mode"]) if data.get("mode") else None
        if mode is None and state not in (State.DISARMED, State.TRIGGERED):
            raise ValueError("armed state without a mode")
        self.state = state
        self.mode = mode
        self.deadline = data.get("deadline")
        self.changed_by = data.get("changed_by")
        self.triggered_by = data.get("triggered_by")
        self.secured = set(data.get("secured", ())) & self.sensors.keys()
