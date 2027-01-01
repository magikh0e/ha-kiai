"""The integration running inside Home Assistant."""

import asyncio
from datetime import timedelta
from http import HTTPStatus
from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.kiai import const as c
from custom_components.kiai.codes import make_code
from custom_components.kiai.diagnostics import async_get_config_entry_diagnostics
from custom_components.kiai.hub import Hub

PANEL = "alarm_control_panel.kiai"
FRONT = "binary_sensor.front"
WINDOW = "binary_sensor.window"
KITCHEN = "binary_sensor.kitchen"
LIVING = "binary_sensor.living"
LEAK = "binary_sensor.leak"
SENSORS = {
    "entry_sensors": [FRONT],
    "perimeter_sensors": [WINDOW],
    "interior_sensors": [KITCHEN, LIVING],
    "hazard_sensors": [LEAK],
}
OUTPUTS = {
    c.CONF_NOTIFY: ["mobile_app_phone"],
    c.CONF_SIRENS: ["siren.hall"],
    c.CONF_LIGHTS: ["light.lamp"],
    c.CONF_TTS: "tts.voice",
    c.CONF_SPEAKERS: ["media_player.nest"],
    c.CONF_VOICE_DELAY: 0,
    c.CONF_SIREN_DELAY: 0,
}


async def setup(hass, *, live=True, **options):
    for entity_id in (FRONT, WINDOW, KITCHEN, LIVING, LEAK):
        hass.states.async_set(entity_id, "off")
    hass.states.async_set("siren.hall", "off")
    hass.states.async_set("light.lamp", "on", {"supported_color_modes": ["hs"]})
    hass.states.async_set("media_player.nest", "idle", {"volume_level": 0.3})
    entry = MockConfigEntry(domain=c.DOMAIN, options={**SENSORS, **options})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    if live:
        entry.runtime_data.async_set_test_mode(False)
        await settle(hass)
    return entry


async def settle(hass):
    await hass.async_block_till_done(wait_background_tasks=False)
    for _ in range(50):
        await asyncio.sleep(0)
    await hass.async_block_till_done(wait_background_tasks=False)


async def do(hass, service, **data):
    await hass.services.async_call(
        "alarm_control_panel", service, {"entity_id": PANEL, **data}, blocking=True
    )
    await settle(hass)


async def change(hass, entity_id, value):
    hass.states.async_set(entity_id, value)
    await settle(hass)


async def forward(hass, freezer, seconds):
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await settle(hass)


def state(hass, entity_id=PANEL):
    return hass.states.get(entity_id).state


async def test_setup_flow(hass: HomeAssistant) -> None:
    hass.states.async_set(FRONT, "off", {"device_class": "door"})
    hass.states.async_set(LEAK, "off", {"device_class": "moisture"})
    result = await hass.config_entries.flow.async_init(
        c.DOMAIN, context={"source": SOURCE_USER}
    )
    suggested = {
        str(key): (key.description or {}).get("suggested_value")
        for key in result["data_schema"].schema
    }
    assert suggested["entry_sensors"] == [FRONT]
    assert suggested["hazard_sensors"] == [LEAK]

    configure = hass.config_entries.flow.async_configure
    result = await configure(result["flow_id"], {})
    assert result["errors"] == {"base": "no_sensors"}
    result = await configure(
        result["flow_id"], {"entry_sensors": [FRONT], "interior_sensors": [FRONT]}
    )
    assert result["errors"] == {"base": "duplicate_sensor"}
    result = await configure(result["flow_id"], {"entry_sensors": [FRONT]})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert state(hass) == "disarmed"
    assert state(hass, "switch.kiai_test_mode") == "on"


async def test_name_and_entity_ids(hass: HomeAssistant, calls) -> None:
    await setup(hass, live=False)
    assert hass.states.get(PANEL).name == "Kiaʻi"
    ours = {e for e in hass.states.async_entity_ids() if "kia" in e}
    assert ours == {
        "alarm_control_panel.kiai",
        "binary_sensor.kiai_hazard",
        "binary_sensor.kiai_problem",
        "binary_sensor.kiai_ready_to_arm",
        "button.kiai_arm_anyway",
        "sensor.kiai_countdown",
        "sensor.kiai_last_event",
        "switch.kiai_test_mode",
    }


async def test_every_options_screen_saves(hass: HomeAssistant, calls) -> None:
    entry = await setup(hass, live=False, **OUTPUTS)
    flow = hass.config_entries.options
    for step in ("sensors", "timing", "cameras", "responses", "presence", "health"):
        before = {**c.DEFAULTS, **entry.options}
        result = await flow.async_init(entry.entry_id)
        result = await flow.async_configure(result["flow_id"], {"next_step_id": step})
        assert result["type"] is FlowResultType.FORM, step
        shown = {
            str(k): k.description["suggested_value"]
            for k in result["data_schema"].schema
            if k.description and k.description.get("suggested_value") is not None
        }
        result = await flow.async_configure(result["flow_id"], shown)
        assert result["type"] is FlowResultType.MENU, (step, result)
        await hass.async_block_till_done()
        assert {**c.DEFAULTS, **entry.options} == before, step
        assert entry.state is ConfigEntryState.LOADED


async def test_pin_screens_and_disarm(hass: HomeAssistant, calls) -> None:
    entry = await setup(hass, **OUTPUTS)
    flow = hass.config_entries.options

    async def add(name, pin):
        result = await flow.async_init(entry.entry_id)
        result = await flow.async_configure(
            result["flow_id"], {"next_step_id": "codes"}
        )
        result = await flow.async_configure(
            result["flow_id"], {"next_step_id": "add_code"}
        )
        result = await flow.async_configure(
            result["flow_id"], {"name": name, "pin": pin}
        )
        await hass.async_block_till_done()
        return result

    assert (await add("A", "12a4"))["errors"] == {"pin": "bad_pin"}
    assert (await add("A", "1234"))["type"] is FlowResultType.MENU
    assert (await add("B", "1234"))["errors"] == {"pin": "pin_in_use"}
    assert "1234" not in str(entry.options)

    await do(hass, "alarm_arm_home")
    assert state(hass) == "armed_home"
    for code in ({}, {"code": "9999"}):
        with pytest.raises(ServiceValidationError):
            await do(hass, "alarm_disarm", **code)
    # Dropping to a weaker mode needs the PIN as well.
    with pytest.raises(ServiceValidationError):
        await do(hass, "alarm_arm_night")
    assert state(hass) == "armed_home"
    await do(hass, "alarm_disarm", code="1234")
    assert state(hass) == "disarmed"
    assert hass.states.get(PANEL).attributes["changed_by"] == "A"


async def test_lockout(hass: HomeAssistant, calls, freezer) -> None:
    await setup(hass, **OUTPUTS, codes=[make_code("A", "1234")])
    await do(hass, "alarm_arm_home")
    for _ in range(5):
        with pytest.raises(ServiceValidationError):
            await do(hass, "alarm_disarm", code="0000")
    with pytest.raises(ServiceValidationError) as err:
        await do(hass, "alarm_disarm", code="1234")
    assert err.value.translation_key == "locked_out"
    assert calls["notify.mobile_app_phone"][-1].data["title"] == "Wrong PINs"
    await forward(hass, freezer, 61)
    await do(hass, "alarm_disarm", code="1234")
    assert state(hass) == "disarmed"


async def test_full_break_in(hass: HomeAssistant, calls, freezer) -> None:
    await setup(hass, **OUTPUTS)
    await do(hass, "alarm_arm_away")
    assert state(hass) == "arming"
    await forward(hass, freezer, 31)
    assert state(hass) == "armed_away"

    await change(hass, FRONT, "on")
    assert state(hass) == "pending"
    assert calls["tts.speak"]
    assert not calls["siren.turn_on"]
    warning = calls["notify.mobile_app_phone"][0].data
    assert warning["title"] == "Disarm now"
    assert "sound" not in warning["data"]["push"]  # not critical yet

    await forward(hass, freezer, 21)
    assert state(hass) == "triggered"
    push = calls["notify.mobile_app_phone"][1].data
    assert push["title"] == "ALARM"
    assert push["data"]["tag"] == warning["data"]["tag"]  # takes its place
    assert push["data"]["push"]["sound"]["critical"] == 1
    assert calls["siren.turn_on"]
    assert calls["light.turn_on"][0].data["rgb_color"] == [255, 0, 0]
    assert calls["media_player.volume_set"][0].data["volume_level"] == 0.8

    await do(hass, "alarm_disarm")
    assert state(hass) == "disarmed"
    assert calls["siren.turn_off"]
    lights = calls["scene.apply"][-1].data["entities"]
    assert lights == {"light.lamp": {"state": "on"}}
    assert calls["media_player.volume_set"][-1].data["volume_level"] == 0.3


async def test_coming_home(hass: HomeAssistant, calls, freezer) -> None:
    await setup(hass, **OUTPUTS, dashboard="/kiai-security")
    await do(hass, "alarm_arm_away")
    end = dt_util.parse_datetime(state(hass, "sensor.kiai_countdown"))
    assert end == hass.states.get(PANEL).attributes["until"].replace(microsecond=0)
    assert 28 <= (end - dt_util.utcnow()).total_seconds() <= 30
    await forward(hass, freezer, 31)
    assert state(hass, "sensor.kiai_countdown") == "unknown"
    await change(hass, FRONT, "on")
    end = dt_util.parse_datetime(state(hass, "sensor.kiai_countdown"))
    assert 18 <= (end - dt_util.utcnow()).total_seconds() <= 20
    warning = calls["notify.mobile_app_phone"][-1].data["data"]
    assert warning["url"] == warning["clickAction"] == "/kiai-security"
    await do(hass, "alarm_disarm")
    cleared = calls["notify.mobile_app_phone"][-1].data
    assert cleared["message"] == "clear_notification"
    assert cleared["data"]["tag"] == warning["tag"]
    assert state(hass, "sensor.kiai_countdown") == "unknown"


async def test_cannot_go_live_without_alerts(hass: HomeAssistant, calls) -> None:
    entry = await setup(hass, live=False)
    with pytest.raises(ServiceValidationError) as err:
        await entry.runtime_data.async_change_test_mode(False)
    assert err.value.translation_key == "no_outputs"
    assert entry.runtime_data.test_mode


async def test_alerts_only_open_this_home_assistant(hass, calls) -> None:
    entry = await setup(hass, live=False, **OUTPUTS)
    flow = hass.config_entries.options
    shown = {
        **{key: value for key, value in OUTPUTS.items()},
        c.CONF_ALARM_VOLUME: 80,
    }
    for path, fine in (
        ("https://evil.example", False),
        ("//evil.example", False),
        ("javascript:x", False),
        ("/kiai-security/home", True),
    ):
        result = await flow.async_init(entry.entry_id)
        result = await flow.async_configure(
            result["flow_id"], {"next_step_id": "responses"}
        )
        result = await flow.async_configure(
            result["flow_id"], {**shown, "dashboard": path}
        )
        assert (result["type"] is FlowResultType.MENU) == fine, path


async def test_test_mode_only_sends_marked_alerts(
    hass: HomeAssistant, calls, freezer
) -> None:
    entry = await setup(hass, live=False, **OUTPUTS)
    await do(hass, "alarm_arm_home")
    with pytest.raises(ServiceValidationError):
        entry.runtime_data.async_set_test_mode(False)
    await change(hass, WINDOW, "on")
    assert state(hass) == "triggered"
    await do(hass, "alarm_disarm")
    assert {name for name, made in calls.items() if made} == {"notify.mobile_app_phone"}
    for push in calls["notify.mobile_app_phone"]:
        assert push.data["title"].startswith("TEST: ")
        assert push.data["data"].keys() <= {"tag", "actions"}  # nothing critical


async def test_light_test_is_visible_on_a_lit_lamp(hass: HomeAssistant, calls) -> None:
    await setup(hass, live=False, **OUTPUTS)
    with patch("custom_components.kiai.responder.FLASH_GAP", 0):
        await hass.services.async_call(
            c.DOMAIN, "test_output", {"output": "lights"}, blocking=True
        )
    assert [x.data["rgb_color"] for x in calls["light.turn_on"]] == [[255, 0, 0]] * 3
    assert len(calls["light.turn_off"]) == 3
    assert calls["scene.turn_on"][-1].data["entity_id"] == "scene.kiai_before_test"


async def test_one_broken_output_does_not_stop_the_rest(
    hass: HomeAssistant, calls
) -> None:
    async def explode(call):
        raise HomeAssistantError("speaker on fire")

    for domain, name in (
        ("notify", "mobile_app_phone"),
        ("media_player", "volume_set"),
        ("scene", "apply"),
        ("tts", "speak"),
    ):
        hass.services.async_register(domain, name, explode)
    await setup(hass, **OUTPUTS)
    await do(hass, "alarm_trigger")
    assert calls["siren.turn_on"]
    assert calls["light.turn_on"]
    await do(hass, "alarm_disarm")
    assert calls["siren.turn_off"]


async def test_refuses_then_forces(hass: HomeAssistant, calls) -> None:
    await setup(hass, **OUTPUTS)
    await change(hass, WINDOW, "on")
    assert state(hass, "binary_sensor.kiai_ready_to_arm") == "off"
    with pytest.raises(ServiceValidationError) as err:
        await do(hass, "alarm_arm_home")
    assert "window" in err.value.translation_placeholders["details"]
    await hass.services.async_call(
        c.DOMAIN, "arm", {"mode": "home", "force": True}, blocking=True
    )
    assert state(hass) == "armed_home"
    assert hass.states.get(PANEL).attributes["not_protected"] == [WINDOW]


async def test_hazard_while_disarmed(hass: HomeAssistant, calls) -> None:
    await setup(hass, **OUTPUTS)
    await change(hass, LEAK, "on")
    assert state(hass) == "disarmed"
    assert state(hass, "binary_sensor.kiai_hazard") == "on"
    assert calls["notify.mobile_app_phone"][0].data["title"] == "Hazard detected"
    assert not calls["siren.turn_on"]


async def test_restart_while_sounding(hass: HomeAssistant, calls, freezer) -> None:
    entry = await setup(hass, **OUTPUTS)
    await do(hass, "alarm_arm_home")
    await change(hass, WINDOW, "on")
    assert state(hass) == "triggered"
    assert await hass.config_entries.async_unload(entry.entry_id)
    await settle(hass)
    assert calls["siren.turn_off"]
    calls["siren.turn_on"].clear()

    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert state(hass) == "triggered"
    assert calls["siren.turn_on"]
    assert entry.runtime_data.test_mode is False

    # Down past the end of the alarm: armed again, and silent.
    assert await hass.config_entries.async_unload(entry.entry_id)
    calls["siren.turn_off"].clear()
    calls["siren.turn_on"].clear()
    freezer.tick(timedelta(seconds=400))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert state(hass) == "armed_home"
    assert calls["siren.turn_off"]
    assert not calls["siren.turn_on"]


async def test_presence_arms_but_not_over_movement(
    hass: HomeAssistant, calls, freezer
) -> None:
    hass.states.async_set("person.a", "home")
    hass.states.async_set("person.b", "home")
    await setup(
        hass, **OUTPUTS, persons=["person.a", "person.b"], presence_action="arm"
    )
    await change(hass, "person.a", "not_home")
    await change(hass, "person.b", "unknown")
    await forward(hass, freezer, 400)
    assert state(hass) == "disarmed"

    await change(hass, "person.b", "not_home")
    await change(hass, KITCHEN, "on")
    await forward(hass, freezer, 301)
    assert state(hass) == "disarmed"
    assert calls["notify.mobile_app_phone"][-1].data["title"] == "Alarm not armed"

    await change(hass, KITCHEN, "off")
    await forward(hass, freezer, 400)
    await change(hass, "person.b", "home")
    await change(hass, "person.b", "not_home")
    await forward(hass, freezer, 301)
    assert state(hass) == "arming"


async def test_offline_sensor_warns_once(hass: HomeAssistant, calls, freezer) -> None:
    await setup(hass, **OUTPUTS)
    await change(hass, KITCHEN, "unavailable")
    for _ in range(14):
        await forward(hass, freezer, 60)
    sent = [x.data["title"] for x in calls["notify.mobile_app_phone"]]
    assert sent == ["Security sensor problem"]
    assert state(hass, "binary_sensor.kiai_problem") == "on"


async def test_problems_stay_in_the_log_after_a_crash(
    hass: HomeAssistant, calls, freezer, hass_storage
) -> None:
    entry = await setup(hass, **OUTPUTS)
    await change(hass, KITCHEN, "unavailable")
    await forward(hass, freezer, 60)
    await forward(hass, freezer, 601)
    saved = hass_storage[f"kiai.{entry.entry_id}"]["data"]["log"]
    assert saved[0]["message"] == "Offline: kitchen"


async def test_unplugged_camera_is_not_a_problem(
    hass: HomeAssistant, calls, freezer
) -> None:
    hass.states.async_set("camera.unplugged", "unavailable")
    hass.states.async_set("camera.fixed", "idle")
    entry = await setup(
        hass,
        **OUTPUTS,
        cameras=["camera.unplugged", "camera.fixed"],
        optional_cameras=["camera.unplugged"],
    )
    evidence = entry.runtime_data.evidence
    for _ in range(12):
        await forward(hass, freezer, 60)
    assert state(hass, "binary_sensor.kiai_problem") == "off"
    assert not calls["notify.mobile_app_phone"]
    await do(hass, "alarm_arm_home")
    assert state(hass) == "armed_home"
    assert evidence.cameras_for(None) == ["camera.fixed"]

    # Plugged in: used again without touching the settings.
    await change(hass, "camera.unplugged", "idle")
    assert evidence.cameras_for(None) == ["camera.unplugged", "camera.fixed"]

    # A camera that should always be on is still reported.
    await change(hass, "camera.fixed", "unavailable")
    for _ in range(12):
        await forward(hass, freezer, 60)
    assert state(hass, "binary_sensor.kiai_problem") == "on"
    assert len(calls["notify.mobile_app_phone"]) == 1


async def test_privacy_follows_the_alarm(hass: HomeAssistant, calls, freezer) -> None:
    hass.states.async_set("switch.privacy", "off")
    entry = await setup(
        hass, live=False, **OUTPUTS, privacy_switches=["switch.privacy"]
    )
    # Our own switch entity loads the real services, so mock them again.
    for name in ("turn_on", "turn_off"):
        calls[f"switch.{name}"] = async_mock_service(hass, "switch", name)
    entry.runtime_data.async_set_test_mode(False)
    await settle(hass)
    assert len(calls["switch.turn_on"]) == 1  # going live, people home
    await do(hass, "alarm_arm_away")
    assert not calls["switch.turn_off"]
    await forward(hass, freezer, 31)
    assert len(calls["switch.turn_off"]) == 1
    await do(hass, "alarm_disarm")
    assert len(calls["switch.turn_on"]) == 2


class Image:
    content = b"jpeg"
    content_type = "image/jpeg"


async def wait_captures(hass):
    await hass.async_block_till_done(wait_background_tasks=False)
    for _ in range(50):
        await asyncio.sleep(0.01)
    await settle(hass)


async def test_evidence(
    hass: HomeAssistant, calls, tmp_path, hass_client, hass_client_no_auth
) -> None:
    hass.config.config_dir = str(tmp_path)
    hass.states.async_set("camera.kitchen", "idle")
    folder = tmp_path / c.EVIDENCE_DIR
    with (
        patch(
            "custom_components.kiai.evidence.async_get_image",
            return_value=Image(),
        ),
        patch("custom_components.kiai.evidence.SHOT_GAP", 0),
    ):
        await setup(hass, **OUTPUTS, cameras=["camera.kitchen"], entry_delay_home=20)
        # Coming home and disarming leaves no pictures behind.
        await do(hass, "alarm_arm_home")
        await change(hass, FRONT, "on")
        await wait_captures(hass)
        assert len(list(folder.iterdir())) == 3
        await do(hass, "alarm_disarm")
        await wait_captures(hass)
        assert list(folder.iterdir()) == []

        # A real alarm keeps them and sends one.
        await change(hass, FRONT, "off")
        await do(hass, "alarm_arm_home")
        await change(hass, WINDOW, "on")
        await wait_captures(hass)
        await do(hass, "alarm_disarm")
        await wait_captures(hass)
    files = list(folder.iterdir())
    assert len(files) == 3
    link = next(
        x.data["data"]["image"]
        for x in calls["notify.mobile_app_phone"]
        if "image" in x.data["data"]
    )

    stranger = await hass_client_no_auth()
    assert (await stranger.get(link)).status == HTTPStatus.OK
    bare = link.split("?")[0]
    assert (await stranger.get(bare)).status == HTTPStatus.UNAUTHORIZED
    (tmp_path / "secrets.yaml").write_text("x")
    member = await hass_client()
    assert (await member.get(bare)).status == HTTPStatus.OK
    for bad in ("secrets.yaml", "x.jpg", "..%5Csecrets.yaml"):
        response = await member.get(f"/api/kiai/evidence/{bad}")
        assert response.status == HTTPStatus.NOT_FOUND
    # Home Assistant itself refuses this one before we see it.
    response = await member.get("/api/kiai/evidence/..%2Fsecrets.yaml")
    assert response.status == HTTPStatus.BAD_REQUEST


async def test_old_evidence_expires(hass: HomeAssistant, calls, tmp_path) -> None:
    hass.config.config_dir = str(tmp_path)
    folder = tmp_path / c.EVIDENCE_DIR
    folder.mkdir()
    old = folder / "20200101_000000_000000_cam.jpg"
    other = folder / "keep.txt"
    stamp = dt_util.now().strftime("%Y%m%d_%H%M%S_%f")
    fresh = folder / f"{stamp}_cam.jpg"
    for path in (old, other, fresh):
        path.write_text("x")
    await setup(hass)
    assert (old.exists(), other.exists(), fresh.exists()) == (False, True, True)


async def test_diagnostics_hide_people_and_codes(hass: HomeAssistant, calls) -> None:
    entry = await setup(
        hass, **OUTPUTS, codes=[make_code("Alice", "1234")], persons=["person.a"]
    )
    text = str(await async_get_config_entry_diagnostics(hass, entry))
    for secret in ("Alice", "person.a", "mobile_app_phone", "salt"):
        assert secret not in text


async def test_output_test_and_removal(
    hass: HomeAssistant, calls, hass_storage
) -> None:
    assert await async_setup_component(hass, "homeassistant", {})
    entry = await setup(hass, live=False, **OUTPUTS)
    await hass.services.async_call(
        c.DOMAIN, "test_output", {"output": "siren"}, blocking=True
    )
    assert calls["siren.turn_on"]
    assert calls["siren.turn_off"]
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert f"{c.DOMAIN}.{entry.entry_id}" not in hass_storage


LIVE = "camera.kiai_live_view"


def place(hass, entity_id, area):
    """Register an entity in an area, keeping the entity id the tests use."""
    area_id = ar.async_get(hass).async_get_or_create(area).id
    domain, name = entity_id.split(".")
    registry = er.async_get(hass)
    entity = registry.async_get_or_create(
        domain, "test", name, suggested_object_id=name
    )
    assert entity.entity_id == entity_id
    registry.async_update_entity(entity_id, area_id=area_id)


async def test_live_view_follows_sensors(hass: HomeAssistant, calls) -> None:
    for entity_id, area in {
        FRONT: "Lanai",
        "camera.lanai": "Lanai",
        KITCHEN: "Kitchen",
        "camera.kitchen": "Kitchen",
        WINDOW: "Attic",
    }.items():
        place(hass, entity_id, area)
    hass.states.async_set("camera.lanai", "idle")
    hass.states.async_set("camera.kitchen", "idle")
    # Picking the live view itself must not make it show itself.
    cameras = [LIVE, "camera.lanai", "camera.kitchen"]
    await setup(hass, live=False, cameras=cameras)

    def showing():
        attributes = hass.states.get(LIVE).attributes
        return attributes["source"], attributes["sensor"]

    assert showing() == ("camera.lanai", None)
    # It follows movement while disarmed and in test mode too.
    await change(hass, KITCHEN, "on")
    assert showing() == ("camera.kitchen", KITCHEN)
    assert hass.states.get(LIVE).attributes["since"]
    # Clearing, or tripping where no camera can see, does not move it.
    await change(hass, KITCHEN, "off")
    await change(hass, WINDOW, "on")
    await change(hass, LIVING, "on")
    assert showing() == ("camera.kitchen", KITCHEN)
    # Neither does a sensor that comes back online already open.
    await change(hass, FRONT, "unavailable")
    await change(hass, FRONT, "on")
    assert showing() == ("camera.kitchen", KITCHEN)
    await change(hass, FRONT, "off")
    await change(hass, FRONT, "on")
    assert showing() == ("camera.lanai", FRONT)
    # An offline camera is not switched to.
    await change(hass, "camera.kitchen", "unavailable")
    await change(hass, KITCHEN, "on")
    assert showing() == ("camera.lanai", FRONT)


async def test_live_view_picture(hass: HomeAssistant, calls, hass_client) -> None:
    hass.states.async_set("camera.kitchen", "idle")
    await setup(hass, cameras=["camera.kitchen"])
    client = await hass_client()
    target = "custom_components.kiai.camera.async_get_image"
    with patch(target, return_value=Image()) as get_image:
        response = await client.get(f"/api/camera_proxy/{LIVE}")
        assert await response.read() == b"jpeg"
        assert get_image.call_args.args[1] == "camera.kitchen"
    # A camera that fails shows a placeholder, never an old or missing picture,
    # and consecutive ones differ so browsers draw them.
    with patch(target, side_effect=HomeAssistantError):
        frames = []
        for _ in range(2):
            response = await client.get(f"/api/camera_proxy/{LIVE}")
            assert response.status == HTTPStatus.OK
            frames.append(await response.read())
    assert all(frame.startswith(b"\xff\xd8") for frame in frames)
    assert frames[0] != frames[1]


async def test_no_live_view_without_cameras(hass: HomeAssistant, calls) -> None:
    await setup(hass)
    assert hass.states.get(LIVE) is None


async def test_settings_saved_during_a_reload_apply(hass: HomeAssistant, calls) -> None:
    hass.states.async_set("camera.kitchen", "idle")
    entry = await setup(hass)
    flows = hass.config_entries.options
    gate = asyncio.Event()
    start = Hub.async_start

    async def slow_start(hub):
        await gate.wait()
        await start(hub)

    async def save(page, values):
        flow = await flows.async_init(entry.entry_id)
        await flows.async_configure(flow["flow_id"], {"next_step_id": page})
        result = await flows.async_configure(flow["flow_id"], values)
        assert result["type"] is FlowResultType.MENU

    health = {"offline_minutes": 99, "low_battery": 15}
    cameras = {"cameras": ["camera.kitchen"], "retention_days": 7}
    with patch.object(Hub, "async_start", slow_start):
        await save("health", health)
        for _ in range(20):
            await asyncio.sleep(0)
        await save("cameras", {**cameras, "camera_power": False})
        gate.set()
        await hass.async_block_till_done()
    assert entry.runtime_data.options["offline_minutes"] == 99
    assert entry.runtime_data.options["cameras"] == ["camera.kitchen"]
    assert hass.states.get(LIVE)


async def test_phones_and_dashboards_have_names(hass: HomeAssistant, calls) -> None:
    async_mock_service(hass, "notify", "mobile_app_sam_s_phone")
    MockConfigEntry(
        domain="mobile_app", data={"device_name": "Sam's phone"}
    ).add_to_hass(hass)
    entry = await setup(hass, live=False, **OUTPUTS)
    flow = hass.config_entries.options
    result = await flow.async_init(entry.entry_id)
    result = await flow.async_configure(
        result["flow_id"], {"next_step_id": "responses"}
    )
    options = result["data_schema"].schema["notify"].config["options"]
    assert {x["value"]: x["label"] for x in options} == {
        "mobile_app_phone": "Phone",
        "mobile_app_sam_s_phone": "Sam's phone",
    }
