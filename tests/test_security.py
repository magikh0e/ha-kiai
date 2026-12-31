"""Ways around the alarm that must stay closed."""

import asyncio
from collections import Counter
from unittest.mock import patch

import pytest
from homeassistant.auth.const import GROUP_ID_READ_ONLY, GROUP_ID_USER
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.kiai import const as c
from custom_components.kiai.codes import Lockout, make_code

from .test_integration import (
    KITCHEN,
    OUTPUTS,
    PANEL,
    WINDOW,
    Image,
    change,
    forward,
    settle,
    setup,
    state,
    wait_captures,
)
from .test_zones import LAB, LAB_DOOR, SHED, SHED_DOOR, do, states, zoned


async def guess(hass, code, panel=PANEL, user=None):
    try:
        await hass.services.async_call(
            "alarm_control_panel",
            "alarm_disarm",
            {"entity_id": panel, "code": code},
            blocking=True,
            context=Context(user_id=user.id if user else None),
        )
    except ServiceValidationError as err:
        return err.translation_key
    return "ok"


async def test_many_guesses_at_once_hit_the_lockout(hass: HomeAssistant, calls) -> None:
    await setup(hass, **OUTPUTS, codes=[make_code("Owner", "0050")])
    await do(hass, "alarm_arm_home")
    results = Counter(
        await asyncio.gather(*(guess(hass, f"{i:04}") for i in range(99)))
    )
    assert results == {"wrong_code": 5, "locked_out": 94}
    assert state(hass) == "armed_home"


async def test_own_pin_does_not_reset_the_count(hass: HomeAssistant, calls) -> None:
    codes = [make_code("Owner", "0063"), make_code("Helper", "2222", ["lab"])]
    await zoned(hass, codes=codes)
    await do(hass, "alarm_arm_home")
    results = []
    for i in range(8):
        if i % 4 == 0:
            results.append(await guess(hass, "2222", LAB))
        results.append(await guess(hass, f"{i:04}"))
    assert results.count("wrong_code") == 5
    assert results[-1] == "locked_out"


async def test_nobody_can_lock_out_someone_else(hass: HomeAssistant, calls) -> None:
    users = [
        await hass.auth.async_create_user(name, group_ids=[GROUP_ID_USER])
        for name in ("Guest", "Owner")
    ]
    await setup(hass, **OUTPUTS, codes=[make_code("Owner", "1111")])
    await do(hass, "alarm_trigger")
    for _ in range(6):
        last = await guess(hass, "0000", user=users[0])
    assert last == "locked_out"
    assert await guess(hass, "1111", user=users[1]) == "ok"


def test_lockouts_get_longer() -> None:
    lockout, now, lengths = Lockout(), 0.0, []
    for _ in range(9):
        while not lockout.failed("x", now):
            pass
        start = now
        while lockout.locked("x", now):
            now += 60
        lengths.append(now - start)
    assert lengths == [60, 120, 240, 480, 960, 1920, 3600, 3600, 3600]


@pytest.mark.parametrize("wait", [0, 31])
async def test_panic_is_no_way_to_disarm(
    hass: HomeAssistant, calls, freezer, wait
) -> None:
    await setup(hass, **OUTPUTS, codes=[make_code("Owner", "1111")])
    await do(hass, "alarm_arm_away")
    if wait:
        await forward(hass, freezer, wait)
    await do(hass, "alarm_trigger")
    await forward(hass, freezer, 301)
    assert state(hass) == "armed_away"


async def test_arming_the_house_leaves_armed_zones_alone(
    hass: HomeAssistant, calls, freezer
) -> None:
    await zoned(hass, codes=[make_code("Owner", "1111")])
    await do(hass, "alarm_arm_home", LAB)
    await do(hass, "alarm_arm_away", SHED)
    await forward(hass, freezer, 31)
    before = states(hass)
    await change(hass, SHED_DOOR, "unavailable")
    await hass.services.async_call(
        c.DOMAIN, "arm", {"mode": "vacation", "force": True}, blocking=True
    )
    await settle(hass)
    assert states(hass)[1:] == before[1:]
    await change(hass, LAB_DOOR, "on")
    assert state(hass, LAB) in ("pending", "triggered")
    await change(hass, SHED_DOOR, "on")
    assert state(hass, SHED) != "disarmed"


async def test_output_test_cannot_silence_an_alarm(hass: HomeAssistant, calls) -> None:
    await setup(hass, **OUTPUTS)
    await do(hass, "alarm_trigger")
    before = len(calls["siren.turn_off"])
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            c.DOMAIN, "test_output", {"output": "siren"}, blocking=True
        )
    assert len(calls["siren.turn_off"]) == before


async def test_actions_respect_permissions(
    hass: HomeAssistant, calls, hass_admin_user
) -> None:
    await setup(hass, **OUTPUTS)
    viewer = await hass.auth.async_create_user("Wall", group_ids=[GROUP_ID_READ_ONLY])
    person = await hass.auth.async_create_user("Guest", group_ids=[GROUP_ID_USER])

    async def call(user, action, **data):
        await hass.services.async_call(
            c.DOMAIN, action, data, blocking=True, context=Context(user_id=user.id)
        )

    for action, data in (
        ("arm", {"mode": "home"}),
        ("set_test_mode", {"enabled": True}),
        ("test_output", {"output": "phones"}),
    ):
        with pytest.raises(Unauthorized):
            await call(viewer, action, **data)
    with pytest.raises(Unauthorized):
        await call(person, "test_output", output="phones")
    assert state(hass) == "disarmed"
    await call(person, "arm", mode="home")
    assert state(hass) == "armed_home"


async def test_one_broken_camera_does_not_stop_the_rest(
    hass: HomeAssistant, calls, tmp_path
) -> None:
    hass.config.config_dir = str(tmp_path)
    for name in ("bad", "good"):
        hass.states.async_set(f"camera.{name}", "idle")

    async def get(_, camera, **kwargs):
        if camera == "camera.bad":
            raise ValueError("bad frame")
        return Image()

    with (
        patch("custom_components.kiai.evidence.async_get_image", side_effect=get),
        patch("custom_components.kiai.evidence.SHOT_GAP", 0),
    ):
        await setup(hass, **OUTPUTS, cameras=["camera.bad", "camera.good"])
        await do(hass, "alarm_arm_home")
        await change(hass, WINDOW, "on")
        await wait_captures(hass)
    assert len(list((tmp_path / c.EVIDENCE_DIR).iterdir())) == 3
    assert any("image" in x.data["data"] for x in calls["notify.mobile_app_phone"])


async def test_privacy_switch_that_was_offline_catches_up(
    hass: HomeAssistant, calls
) -> None:
    hass.states.async_set("switch.privacy", "off")
    await setup(hass, **OUTPUTS, privacy_switches=["switch.privacy"])
    on = async_mock_service(hass, "switch", "turn_on")
    off = async_mock_service(hass, "switch", "turn_off")
    await change(hass, "switch.privacy", "unavailable")
    await change(hass, "switch.privacy", "off")
    assert [x.data["entity_id"] for x in on] == [["switch.privacy"]]
    # Switching it by hand is respected.
    on.clear()
    await change(hass, "switch.privacy", "on")
    await change(hass, "switch.privacy", "off")
    assert not on
    assert not off


@pytest.mark.parametrize("damage", ["broken", "missing"])
async def test_lost_state_is_reported(
    hass: HomeAssistant, calls, hass_storage, damage
) -> None:
    entry = await setup(hass, **OUTPUTS)
    await do(hass, "alarm_arm_home")
    await hass.config_entries.async_unload(entry.entry_id)
    key = f"kiai.{entry.entry_id}"
    if damage == "missing":
        hass_storage.pop(key)
    else:
        hass_storage[key]["data"]["engine"] = {"state": "x"}
    calls["notify.mobile_app_phone"].clear()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    titles = [x.data["title"] for x in calls["notify.mobile_app_phone"]]
    assert titles == ["Alarm state lost"]


async def test_first_start_is_not_a_lost_state(hass: HomeAssistant, calls) -> None:
    await setup(hass, **OUTPUTS, live=False)
    assert not calls["notify.mobile_app_phone"]


async def test_unknown_sensor_is_reported(hass: HomeAssistant, calls, freezer) -> None:
    await setup(hass, **OUTPUTS)
    await do(hass, "alarm_arm_home")
    await change(hass, WINDOW, "unknown")
    for _ in range(12):
        await forward(hass, freezer, 60)
    assert state(hass, "binary_sensor.kiai_problem") == "on"
    last = calls["notify.mobile_app_phone"][-1].data
    assert last["title"] == "Security sensor problem"
    assert last["data"]["priority"] == "high"


async def test_repeated_movement_does_not_flood(hass: HomeAssistant, calls) -> None:
    await setup(hass, **OUTPUTS, exit_delay=0)
    await do(hass, "alarm_arm_away")
    for _ in range(10):
        await change(hass, KITCHEN, "on")
        await change(hass, KITCHEN, "off")
    titles = [x.data["title"] for x in calls["notify.mobile_app_phone"]]
    assert titles.count("Movement detected") == 1


async def test_siren_survives_a_cancelled_call(hass: HomeAssistant, calls) -> None:
    tries = []

    async def cancel(call):
        tries.append(1)
        raise asyncio.CancelledError

    hass.services.async_register("siren", "turn_on", cancel)
    with patch("custom_components.kiai.responder.SIREN_EVERY", 0.01):
        await setup(hass, **OUTPUTS)
        await do(hass, "alarm_trigger")
        await asyncio.sleep(0.2)
        assert len(tries) > 2
        await do(hass, "alarm_disarm")


async def test_names_cannot_carry_links(hass: HomeAssistant, calls) -> None:
    await setup(hass)
    name = "Window ![x](https://evil.example/a.png) | <b>"
    hass.states.async_set(WINDOW, "on", {"friendly_name": name})
    await settle(hass)
    with pytest.raises(HomeAssistantError) as err:
        await do(hass, "alarm_arm_home")
    assert not set("[]|<>") & set(err.value.translation_placeholders["details"])


async def test_arm_anyway_needs_the_pin_of_the_same_user(
    hass: HomeAssistant, calls
) -> None:
    users = [
        await hass.auth.async_create_user(name, group_ids=[GROUP_ID_USER])
        for name in ("Owner", "Guest")
    ]
    await setup(hass, **OUTPUTS, codes=[make_code("Owner", "1111")], code_to_arm=True)
    hub = hass.config_entries.async_entries("kiai")[0].runtime_data
    await change(hass, WINDOW, "on")

    async def arm(code=None):
        with pytest.raises(ServiceValidationError) as err:
            await hass.services.async_call(
                "alarm_control_panel",
                "alarm_arm_home",
                {"entity_id": PANEL} | ({"code": code} if code else {}),
                blocking=True,
                context=Context(user_id=users[0].id),
            )
        return err.value.translation_key

    # Without a PIN there is nothing to repeat.
    assert await arm() in ("missing_code", "code_arm_required")
    assert hub.refusal is None
    assert await arm("1111") == "not_ready"
    for user in (users[1].id, None):
        with pytest.raises(ServiceValidationError):
            await hub.async_arm_anyway("Guest", user)
    assert state(hass) == "disarmed"
    await hub.async_arm_anyway("Owner", users[0].id)
    await settle(hass)
    assert state(hass) == "armed_home"


async def test_test_mode_screen_takes_a_pin(hass: HomeAssistant, calls) -> None:
    codes = [make_code("Owner", "1111"), make_code("Helper", "2222", ["lab"])]
    entry = await zoned(hass, codes=codes)
    hub, flow = entry.runtime_data, hass.config_entries.options
    result = await flow.async_init(entry.entry_id)
    result = await flow.async_configure(
        result["flow_id"], {"next_step_id": "test_mode"}
    )
    for pin, error in (
        ({}, "test_mode_code"),
        ({"pin": "9999"}, "wrong_code"),
        ({"pin": "2222"}, "wrong_zone"),
    ):
        result = await flow.async_configure(result["flow_id"], {"enabled": True, **pin})
        assert result["errors"] == {"base": error}
        assert not hub.test_mode
    result = await flow.async_configure(
        result["flow_id"], {"enabled": True, "pin": "1111"}
    )
    assert result["type"] == "menu"
    assert hub.test_mode
