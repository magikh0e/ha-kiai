"""Buttons on phone alerts."""

import asyncio
from unittest.mock import patch

import pytest
from homeassistant.auth.const import GROUP_ID_READ_ONLY, GROUP_ID_USER
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.kiai import const as c
from custom_components.kiai.codes import make_code
from custom_components.kiai.diagnostics import async_get_config_entry_diagnostics
from custom_components.kiai.phone_buttons import EVENT

from .test_integration import (
    FRONT,
    KITCHEN,
    OUTPUTS,
    WINDOW,
    Image,
    change,
    forward,
    settle,
    setup,
    state,
    wait_captures,
)
from .test_zones import LAB, LAB_DOOR, SHED_DOOR, do, states, zoned

PERSON = "person.owner"
PRESENCE = {
    c.CONF_PERSONS: [PERSON],
    c.CONF_PRESENCE_ACTION: c.PRESENCE_REMIND,
    c.CONF_PRESENCE_MINUTES: 5,
}


@pytest.fixture
async def user(hass: HomeAssistant):
    return await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_USER])


def sent(calls):
    """Return the last alert."""
    return calls["notify.mobile_app_phone"][-1].data


def titles(calls):
    """Return the buttons on the last alert, by title."""
    return {b["title"]: b for b in sent(calls)["data"].get("actions", [])}


async def tap(hass, action, user=None):
    key = action["action"] if isinstance(action, dict) else action
    context = Context(user_id=user.id if user else None)
    hass.bus.async_fire(EVENT, {"action": key}, context=context)
    await settle(hass)


async def leave(hass, freezer):
    await change(hass, PERSON, "home")
    await change(hass, PERSON, "not_home")
    await forward(hass, freezer, 301)


# ---- silence -----------------------------------------------------------------


async def test_silence_quiets_but_does_not_disarm(
    hass: HomeAssistant, calls, user
) -> None:
    await setup(hass, **OUTPUTS, codes=[make_code("Owner", "1111")])
    await do(hass, "alarm_arm_home")
    await change(hass, WINDOW, "on")
    button = titles(calls)["Silence"]
    assert button["authenticationRequired"] is True
    assert calls["siren.turn_on"]
    sirens = len(calls["siren.turn_on"])

    await tap(hass, button, user)
    assert calls["siren.turn_off"]
    assert state(hass) == "triggered"
    assert "Silenced by Owner" in sent(calls)["message"]
    assert not titles(calls)
    assert len(calls["siren.turn_on"]) == sirens

    # Tapped again, or on a second phone: nothing more happens.
    alerts = len(calls["notify.mobile_app_phone"])
    await tap(hass, button, user)
    assert len(calls["notify.mobile_app_phone"]) == alerts


async def test_silence_ends_with_the_alarm(
    hass: HomeAssistant, calls, freezer, user
) -> None:
    entry = await setup(hass, **OUTPUTS)
    await do(hass, "alarm_arm_home")
    await change(hass, WINDOW, "on")
    old = titles(calls)["Silence"]
    await tap(hass, old, user)
    await forward(hass, freezer, 301)
    assert state(hass) == "armed_home"
    assert not entry.runtime_data.silenced

    await change(hass, WINDOW, "off")
    calls["siren.turn_on"].clear()
    await change(hass, WINDOW, "on")
    assert calls["siren.turn_on"]
    new = titles(calls)["Silence"]
    assert new["action"] != old["action"]
    # The button of the first alarm cannot quiet the second.
    await tap(hass, old, user)
    assert not entry.runtime_data.silenced


async def test_alarm_in_another_zone_is_heard(
    hass: HomeAssistant, calls, freezer, user
) -> None:
    entry = await zoned(hass)
    await do(hass, "alarm_arm_home")
    await forward(hass, freezer, 31)
    await change(hass, WINDOW, "on")
    await tap(hass, titles(calls)["Silence"], user)
    calls["siren.turn_on"].clear()
    await change(hass, SHED_DOOR, "on")
    assert calls["siren.turn_on"]
    assert not entry.runtime_data.silenced
    assert "Silence" in titles(calls)


async def test_panic_after_silence_sounds_again(
    hass: HomeAssistant, calls, user
) -> None:
    await setup(hass, **OUTPUTS)
    await do(hass, "alarm_trigger")
    await tap(hass, titles(calls)["Silence"], user)
    calls["siren.turn_on"].clear()
    await do(hass, "alarm_trigger")
    assert calls["siren.turn_on"]
    assert "Silence" in titles(calls)


async def test_silence_survives_a_restart(hass: HomeAssistant, calls, user) -> None:
    entry = await setup(hass, **OUTPUTS)
    await do(hass, "alarm_trigger")
    button = titles(calls)["Silence"]
    await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    # Still sounding, and the button on the phone still works.
    await tap(hass, button, user)
    assert entry.runtime_data.silenced

    calls["siren.turn_on"].clear()
    await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    assert state(hass) == "triggered"
    assert not calls["siren.turn_on"]


async def test_picture_keeps_the_button_or_the_silenced_note(
    hass: HomeAssistant, calls, user, tmp_path
) -> None:
    hass.config.config_dir = str(tmp_path)
    hass.states.async_set("camera.kitchen", "idle")
    ready = asyncio.Event()

    async def slow(*_, **__):
        await ready.wait()
        return Image()

    with (
        patch("custom_components.kiai.evidence.async_get_image", side_effect=slow),
        patch("custom_components.kiai.evidence.SHOT_GAP", 0),
    ):
        await setup(hass, **OUTPUTS, cameras=["camera.kitchen"])
        await do(hass, "alarm_trigger")
        first = titles(calls)["Silence"]
        ready.set()
        await wait_captures(hass)
        assert "image" in sent(calls)["data"]
        assert titles(calls)["Silence"]["action"] == first["action"]
        await do(hass, "alarm_disarm")

        ready.clear()
        await do(hass, "alarm_trigger")
        await tap(hass, titles(calls)["Silence"], user)
        ready.set()
        await wait_captures(hass)
    assert "image" in sent(calls)["data"]
    assert "Silenced, but on" in sent(calls)["message"]
    assert not titles(calls)


async def test_nothing_to_silence(hass: HomeAssistant, calls) -> None:
    await setup(hass, **{c.CONF_NOTIFY: ["mobile_app_phone"]})
    await do(hass, "alarm_trigger")
    assert sent(calls)["title"] == "ALARM"
    assert not titles(calls)


# ---- panic -------------------------------------------------------------------


async def test_panic_from_movement(hass: HomeAssistant, calls, freezer, user) -> None:
    await setup(hass, **OUTPUTS)
    await do(hass, "alarm_arm_away")
    await forward(hass, freezer, 31)
    await change(hass, KITCHEN, "on")
    assert sent(calls)["title"] == "Movement detected"
    await tap(hass, titles(calls)["Panic"], user)
    assert state(hass) == "triggered"
    assert "by Owner" in sent(calls)["message"]


async def test_panic_sounds_the_zone_of_the_alert(
    hass: HomeAssistant, calls, freezer, user
) -> None:
    await zoned(hass)
    await do(hass, "alarm_arm_away", LAB)
    await forward(hass, freezer, 31)
    await change(hass, LAB_DOOR, "on")
    assert sent(calls)["title"] == "Disarm now"
    await tap(hass, titles(calls)["Panic"], user)
    assert states(hass) == ["disarmed", "triggered", "disarmed"]


# ---- arming ------------------------------------------------------------------


async def test_reminder_arms(hass: HomeAssistant, calls, freezer, user) -> None:
    await setup(hass, **OUTPUTS, **PRESENCE)
    await leave(hass, freezer)
    assert sent(calls)["title"] == "Everyone has left"
    await tap(hass, titles(calls)["Arm now"], user)
    assert state(hass) == "arming"
    assert sent(calls)["message"] == "Arming (away), leave within 30 seconds."


async def test_arm_anyway_skips_only_what_it_named(
    hass: HomeAssistant, calls, freezer, user
) -> None:
    await setup(hass, **OUTPUTS, **PRESENCE)
    await change(hass, WINDOW, "on")
    await leave(hass, freezer)
    await tap(hass, titles(calls)["Arm now"], user)
    assert state(hass) == "disarmed"
    assert sent(calls)["title"] == "Not armed"
    assert "window is open" in sent(calls)["message"]
    first = titles(calls)["Arm anyway"]

    # Something else went wrong since: ask again instead of skipping it unseen.
    await change(hass, KITCHEN, "unavailable")
    await tap(hass, first, user)
    assert state(hass) == "disarmed"
    assert "kitchen is offline" in sent(calls)["message"]
    await tap(hass, titles(calls)["Arm anyway"], user)
    assert state(hass) == "arming"


async def test_refused_automation_tells_the_phones(
    hass: HomeAssistant, calls, user
) -> None:
    await setup(hass, **OUTPUTS)
    await change(hass, WINDOW, "on")
    with pytest.raises(ServiceValidationError):
        await do(hass, "alarm_arm_home")
    await settle(hass)
    assert sent(calls)["title"] == "Not armed"
    await tap(hass, titles(calls)["Arm anyway"], user)
    assert state(hass) == "armed_home"


async def test_refused_person_is_not_alerted(hass: HomeAssistant, calls, user) -> None:
    await setup(hass, **OUTPUTS)
    await change(hass, WINDOW, "on")
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "alarm_control_panel",
            "alarm_arm_home",
            {"entity_id": "alarm_control_panel.kiai"},
            blocking=True,
            context=Context(user_id=user.id),
        )
    await settle(hass)
    assert not calls["notify.mobile_app_phone"]


async def test_reminder_arms_only_the_zones_left(
    hass: HomeAssistant, calls, freezer, user
) -> None:
    await zoned(hass, **PRESENCE)
    await do(hass, "alarm_arm_away")
    await forward(hass, freezer, 31)
    await do(hass, "alarm_disarm", LAB)
    await leave(hass, freezer)
    assert sent(calls)["message"] == "Not armed: Lab."
    await tap(hass, titles(calls)["Arm now"], user)
    assert sent(calls)["message"] == "Lab: Arming (away), leave within 30 seconds."
    assert states(hass) == ["armed_away", "arming", "armed_away"]


async def test_no_arm_button_when_it_takes_a_pin(
    hass: HomeAssistant, calls, freezer
) -> None:
    codes = [make_code("Owner", "1111")]
    options = {c.CONF_CODES: codes, c.CONF_CODE_TO_ARM: True}
    await setup(hass, **OUTPUTS, **PRESENCE, **options)
    await leave(hass, freezer)
    assert sent(calls)["title"] == "Everyone has left"
    assert not titles(calls)


async def test_no_arm_button_while_armed(hass: HomeAssistant, calls) -> None:
    await setup(hass, **OUTPUTS)
    await do(hass, "alarm_arm_home")
    await change(hass, KITCHEN, "unavailable")
    with pytest.raises(ServiceValidationError):
        await do(hass, "alarm_arm_away")
    await settle(hass)
    assert sent(calls)["title"] == "Not armed"
    assert not titles(calls)


# ---- misuse ------------------------------------------------------------------


async def test_who_may_tap(hass: HomeAssistant, calls, user) -> None:
    entry = await setup(hass, **OUTPUTS)
    hub = entry.runtime_data
    guest = await hass.auth.async_create_user("Guest", group_ids=[GROUP_ID_READ_ONLY])
    gone = await hass.auth.async_create_user("Gone", group_ids=[GROUP_ID_USER])
    await hass.auth.async_update_user(gone, is_active=False)
    await do(hass, "alarm_trigger")
    button = titles(calls)["Silence"]
    for who in (None, guest, gone):
        await tap(hass, button, who)
        assert not hub.silenced
    alerts = len(calls["notify.mobile_app_phone"])
    await tap(hass, "KIAI_guess", guest)
    assert len(calls["notify.mobile_app_phone"]) == alerts
    await tap(hass, button, user)
    assert hub.silenced


async def test_made_up_and_old_buttons(
    hass: HomeAssistant, calls, freezer, user
) -> None:
    await setup(hass, **OUTPUTS, **PRESENCE)
    await leave(hass, freezer)
    button = titles(calls)["Arm now"]
    await forward(hass, freezer, 3601)
    for action in (button, "KIAI_", "KIAI_silence"):
        await tap(hass, action, user)
        assert state(hass) == "disarmed"
        assert sent(calls)["title"] == "Button not used"
    # Somebody else's buttons are none of our business.
    alerts = len(calls["notify.mobile_app_phone"])
    for data in ({"action": "OPEN_GARAGE"}, {"action": 5}, {"action": None}, {}):
        hass.bus.async_fire(EVENT, data, context=Context(user_id=user.id))
        await settle(hass)
    assert len(calls["notify.mobile_app_phone"]) == alerts


async def test_pin_added_later_stops_the_button(
    hass: HomeAssistant, calls, freezer, user
) -> None:
    entry = await setup(hass, **OUTPUTS, **PRESENCE)
    await leave(hass, freezer)
    button = titles(calls)["Arm now"]
    entry.runtime_data.options |= {
        c.CONF_CODES: [make_code("Owner", "1111")],
        c.CONF_CODE_TO_ARM: True,
    }
    await tap(hass, button, user)
    assert state(hass) == "disarmed"
    assert sent(calls)["title"] == "Not armed"


async def test_keys_stay_out_of_diagnostics_and_events(
    hass: HomeAssistant, calls, user
) -> None:
    entry = await setup(hass, **OUTPUTS)
    events = []
    hass.bus.async_listen(c.EVENT, lambda event: events.append(event.data))
    await do(hass, "alarm_trigger")
    button = titles(calls)["Silence"]
    await tap(hass, button, user)
    key = button["action"].removeprefix("KIAI_")
    assert len(key) == 32
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    everything = f"{diagnostics}{events}{hass.states.async_all()}"
    assert key not in everything
    assert [e["kind"] for e in events] == ["triggered", "silenced"]


async def test_damaged_buttons_do_not_stop_the_alarm(
    hass: HomeAssistant, calls, hass_storage
) -> None:
    entry = await setup(hass, **OUTPUTS)
    await do(hass, "alarm_arm_home")
    await hass.config_entries.async_unload(entry.entry_id)
    hass_storage[f"kiai.{entry.entry_id}"]["data"]["buttons"] = {"x": {"press": "?"}}
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert state(hass) == "armed_home"


async def test_buttons_can_be_tried_in_test_mode(
    hass: HomeAssistant, calls, user
) -> None:
    entry = await setup(hass, live=False, **OUTPUTS)
    await do(hass, "alarm_arm_night")
    await change(hass, FRONT, "on")
    assert sent(calls)["title"] == "TEST: Disarm now"
    await tap(hass, titles(calls)["Panic"], user)
    assert sent(calls)["title"] == "TEST: ALARM"
    await tap(hass, titles(calls)["Silence"], user)
    assert "Silenced by Owner" in sent(calls)["message"]
    assert entry.runtime_data.silenced
    assert not calls["siren.turn_on"]
