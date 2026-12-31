"""Rules of the alarm, with plain numbers for time."""

import pytest

from custom_components.kiai.engine import (
    Engine,
    Kind,
    Mode,
    NotReadyError,
    Role,
    Sensor,
    Settings,
    State,
    Status,
    WrongStateError,
)

OPEN, CLOSED, UNKNOWN = Status.OPEN, Status.CLOSED, Status.UNKNOWN
ZONES = [
    Sensor("front", Role.ENTRY, "front"),
    Sensor("window", Role.PERIMETER, "window"),
    Sensor("kitchen", Role.INTERIOR, "kitchen"),
    Sensor("living_motion", Role.INTERIOR, "govee"),
    Sensor("living_occupancy", Role.INTERIOR, "govee"),
    Sensor("leak", Role.HAZARD, "leak"),
    Sensor("jeep", Role.VEHICLE, "jeep"),
]


def make(**settings):
    engine = Engine(ZONES, Settings(**settings))
    for zone in ZONES:
        engine.update(zone.entity_id, CLOSED, 0)
    return engine


def armed(mode=Mode.AWAY, **settings):
    engine = make(**settings)
    engine.arm(mode, 0)
    engine.tick(30)
    assert engine.state is State.ARMED
    return engine


def kinds(events):
    return [e.kind for e in events]


def test_exit_delay_then_armed():
    engine = make()
    assert kinds(engine.arm(Mode.AWAY, 0)) == [Kind.ARMING]
    engine.update("front", OPEN, 5)
    engine.update("kitchen", OPEN, 6)
    engine.update("front", CLOSED, 10)
    assert engine.tick(29.9) == []
    assert kinds(engine.tick(30)) == [Kind.ARMED]
    assert engine.bypassed == ()


@pytest.mark.parametrize("mode", [Mode.HOME, Mode.NIGHT])
def test_no_exit_delay_with_people_inside(mode):
    engine = make()
    assert kinds(engine.arm(mode, 0)) == [Kind.ARMED]


def test_entry_delay_then_alarm():
    engine = armed()
    assert kinds(engine.update("front", OPEN, 100)) == [Kind.PENDING]
    # Walking in, and shutting the door again, changes nothing.
    assert engine.update("kitchen", OPEN, 101) == []
    assert engine.update("living_motion", OPEN, 102) == []
    assert engine.update("front", CLOSED, 103) == []
    assert engine.tick(119) == []
    event = engine.tick(120)[0]
    assert (event.kind, event.entity_id) == (Kind.TRIGGERED, "front")


def test_disarm_in_time():
    engine = armed()
    engine.update("front", OPEN, 100)
    event = engine.disarm("me")[0]
    assert event.previous is State.PENDING
    assert engine.tick(500) == []


def test_home_mode_door_is_instant():
    engine = armed(Mode.HOME)
    assert kinds(engine.update("front", OPEN, 100)) == [Kind.TRIGGERED]


def test_window_is_instant_even_during_entry_delay():
    engine = armed()
    engine.update("front", OPEN, 100)
    assert kinds(engine.update("window", OPEN, 101)) == [Kind.TRIGGERED]


@pytest.mark.parametrize("mode", [Mode.HOME, Mode.NIGHT])
def test_interior_ignored_when_people_are_home(mode):
    engine = armed(mode)
    assert engine.update("kitchen", OPEN, 100) == []


def test_movement_needs_a_second_device():
    engine = armed()
    assert kinds(engine.update("living_motion", OPEN, 100)) == [Kind.UNCONFIRMED]
    # Same physical sensor, second entity: not a confirmation.
    assert kinds(engine.update("living_occupancy", OPEN, 101)) == [Kind.UNCONFIRMED]
    assert kinds(engine.update("kitchen", OPEN, 110)) == [Kind.TRIGGERED]


def test_confirmation_window_expires():
    engine = armed()
    engine.update("living_motion", OPEN, 100)
    assert kinds(engine.update("kitchen", OPEN, 221)) == [Kind.UNCONFIRMED]


def test_movement_alone_when_confirmation_is_off():
    engine = armed(confirm_motion=False)
    assert kinds(engine.update("kitchen", OPEN, 100)) == [Kind.TRIGGERED]


def test_refuses_when_open_or_offline():
    engine = make()
    engine.update("window", OPEN, 1)
    engine.update("kitchen", UNKNOWN, 1)
    with pytest.raises(NotReadyError) as err:
        engine.arm(Mode.AWAY, 2)
    assert err.value.open == ("window",)
    assert err.value.offline == ("kitchen",)
    assert engine.state is State.DISARMED


def test_open_exit_door_only_blocks_modes_without_exit_delay():
    engine = make()
    engine.update("front", OPEN, 1)
    with pytest.raises(NotReadyError):
        engine.arm(Mode.HOME, 2)
    engine.arm(Mode.AWAY, 2)
    assert engine.state is State.ARMING


def test_refused_mode_change_keeps_protection():
    engine = armed(Mode.HOME)
    engine.update("kitchen", UNKNOWN, 50)
    with pytest.raises(NotReadyError):
        engine.arm(Mode.AWAY, 51)
    assert (engine.state, engine.mode) == (State.ARMED, Mode.HOME)


def test_forced_open_door_protected_once_closed():
    engine = make()
    engine.update("window", OPEN, 1)
    events = engine.arm(Mode.HOME, 2, force=True)
    assert events[0].skipped == ("window",)
    engine.update("window", CLOSED, 10)
    assert engine.bypassed == ()
    assert kinds(engine.update("window", OPEN, 20)) == [Kind.TRIGGERED]


def test_door_left_open_after_exit_is_reported():
    engine = make()
    engine.arm(Mode.AWAY, 0)
    engine.update("front", OPEN, 5)
    assert engine.tick(30)[0].skipped == ("front",)


def test_door_opened_while_offline_still_trips():
    engine = armed()
    engine.update("window", UNKNOWN, 100)
    assert kinds(engine.update("window", OPEN, 200)) == [Kind.TRIGGERED]


def test_never_closed_door_coming_online_only_warns():
    engine = make()
    engine.update("window", UNKNOWN, 1)
    engine.arm(Mode.HOME, 2, force=True)
    assert kinds(engine.update("window", OPEN, 3)) == [Kind.LATE_OPEN]


def test_motion_sensor_reconnecting_is_not_movement():
    engine = armed(confirm_motion=False)
    engine.update("kitchen", UNKNOWN, 100)
    assert engine.update("kitchen", OPEN, 200) == []


def test_alarm_times_out_and_rearms():
    engine = armed()
    engine.update("window", OPEN, 100)
    assert kinds(engine.update("kitchen", OPEN, 150)) == [Kind.ACTIVITY]
    event = engine.tick(400)[0]
    assert (event.kind, event.skipped) == (Kind.REARMED, ("window",))
    engine.update("window", CLOSED, 410)
    assert kinds(engine.update("window", OPEN, 420)) == [Kind.TRIGGERED]


def test_hazard_works_disarmed_and_never_changes_the_alarm():
    engine = make()
    assert kinds(engine.update("leak", OPEN, 1)) == [Kind.HAZARD]
    assert engine.state is State.DISARMED
    assert engine.hazards == ("leak",)
    assert kinds(engine.update("leak", CLOSED, 2)) == [Kind.HAZARD_CLEAR]


def test_vehicle_alerts_only_while_armed():
    engine = make()
    assert engine.update("jeep", OPEN, 1) == []
    engine.update("jeep", CLOSED, 2)
    engine.arm(Mode.HOME, 3)
    assert kinds(engine.update("jeep", OPEN, 4)) == [Kind.VEHICLE]
    assert engine.state is State.ARMED
    engine.update("jeep", UNKNOWN, 5)
    assert engine.update("jeep", OPEN, 6) == []


def test_panic():
    engine = make()
    assert kinds(engine.panic(0)) == [Kind.TRIGGERED]
    with pytest.raises(WrongStateError):
        engine.arm(Mode.HOME, 1, force=True)
    assert kinds(engine.tick(300)) == [Kind.DISARMED]


def test_panic_while_leaving_cannot_disarm():
    engine = make()
    engine.arm(Mode.AWAY, 0)
    engine.panic(5)
    assert kinds(engine.tick(305)) == [Kind.REARMED]
    assert engine.mode is Mode.AWAY


def test_overdue_deadline_settles_before_new_reading():
    engine = armed()
    engine.update("front", OPEN, 100)
    assert kinds(engine.update("kitchen", OPEN, 125)) == [Kind.TRIGGERED, Kind.ACTIVITY]


def test_survives_restart():
    engine = armed()
    engine.update("front", OPEN, 100)
    copy = Engine(ZONES, Settings())
    copy.load(engine.dump())
    assert copy.dump() == engine.dump()
    assert kinds(copy.tick(130)) == [Kind.TRIGGERED]


def test_rejects_corrupt_state():
    engine = make()
    with pytest.raises(ValueError):
        engine.load({"state": "armed", "mode": None})
    assert engine.state is State.DISARMED
