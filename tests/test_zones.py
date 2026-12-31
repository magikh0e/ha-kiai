"""Zones: parts of the property with their own panel that follow the house."""

from pathlib import Path

import pytest
import voluptuous as vol
import yaml
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import Template
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.kiai import const as c
from custom_components.kiai.codes import make_code, match_code

from .test_integration import (
    FRONT,
    KITCHEN,
    OUTPUTS,
    PANEL,
    SENSORS,
    WINDOW,
    change,
    forward,
    settle,
    setup,
    state,
)

LAB = "alarm_control_panel.kiai_lab"
SHED = "alarm_control_panel.kiai_shed"
LAB_DOOR = "binary_sensor.lab_door"
LAB_MOTION = "binary_sensor.lab_motion"
SHED_DOOR = "binary_sensor.shed_door"
ALL = {
    **SENSORS,
    "entry_sensors": [FRONT, LAB_DOOR],
    "perimeter_sensors": [WINDOW, SHED_DOOR],
    "interior_sensors": [*SENSORS["interior_sensors"], LAB_MOTION],
}


def place(hass, entity_id, area):
    """Register an entity in an area, as a real integration would."""
    domain, name = entity_id.split(".")
    registry = er.async_get(hass)
    entry = registry.async_get_or_create(domain, "demo", name, suggested_object_id=name)
    assert entry.entity_id == entity_id
    area_id = ar.async_get(hass).async_get_or_create(area).id
    registry.async_update_entity(entity_id, area_id=area_id)
    return area_id


def zone(zone_id, *areas, **options):
    return {
        **c.ZONE_DEFAULTS,
        "id": zone_id,
        "name": zone_id.title(),
        "areas": list(areas),
        **options,
    }


async def zoned(hass, *, live=True, lab=None, shed=None, **options):
    """Set up a house with a lab and a shed."""
    lab_area = place(hass, LAB_DOOR, "Lab")
    place(hass, LAB_MOTION, "Lab")
    shed_area = place(hass, SHED_DOOR, "Shed")
    for entity_id in (LAB_DOOR, LAB_MOTION, SHED_DOOR):
        hass.states.async_set(entity_id, "off")
    zones = [
        zone("lab", lab_area, **(lab or {})),
        zone("shed", shed_area, **shed or {}),
    ]
    options = {**OUTPUTS, **ALL, c.CONF_ZONES: zones, **options}
    return await setup(hass, live=live, **options)


async def do(hass, service, panel=PANEL, **data):
    await hass.services.async_call(
        "alarm_control_panel", service, {"entity_id": panel, **data}, blocking=True
    )
    await settle(hass)


def states(hass):
    return [state(hass, panel) for panel in (PANEL, LAB, SHED)]


async def night(hass, freezer, **data):
    await do(hass, "alarm_arm_night", **data)
    await forward(hass, freezer, 31)


async def test_night_in_the_house_arms_the_rest_fully(
    hass: HomeAssistant, calls, freezer
) -> None:
    await zoned(hass)
    assert hass.states.get(LAB).name == "Kiaʻi Lab"
    await do(hass, "alarm_arm_night")
    assert states(hass) == ["armed_night", "arming", "arming"]
    await forward(hass, freezer, 31)
    assert states(hass) == ["armed_night", "armed_away", "armed_away"]

    # Movement in the house at night is people; in the lab it is an intruder.
    await change(hass, KITCHEN, "on")
    assert states(hass) == ["armed_night", "armed_away", "armed_away"]
    await change(hass, LAB_MOTION, "on")
    assert states(hass) == ["armed_night", "triggered", "armed_away"]
    push = calls["notify.mobile_app_phone"][-1].data
    assert push["title"] == "ALARM"
    assert push["message"].startswith("Alarm in Lab: ")
    assert push["data"]["tag"] == "kiai_alarm_lab"
    assert calls["siren.turn_on"]


async def test_working_in_the_lab_at_night(hass: HomeAssistant, calls, freezer) -> None:
    await zoned(hass)
    await night(hass, freezer)
    await do(hass, "alarm_disarm", LAB)
    assert states(hass) == ["armed_night", "disarmed", "armed_away"]
    await change(hass, LAB_DOOR, "on")
    await change(hass, LAB_MOTION, "on")
    # Pressing the house's button again does not lock you in.
    await do(hass, "alarm_arm_night")
    assert states(hass) == ["armed_night", "disarmed", "armed_away"]
    await change(hass, SHED_DOOR, "on")
    assert states(hass) == ["armed_night", "disarmed", "triggered"]


async def test_disarming_the_house(hass: HomeAssistant, calls, freezer) -> None:
    await zoned(hass, shed={"when_disarmed": "disarm"})
    await night(hass, freezer)
    await do(hass, "alarm_disarm")
    assert states(hass) == ["disarmed", "armed_away", "disarmed"]


async def test_one_zone_does_not_silence_another(
    hass: HomeAssistant, calls, freezer
) -> None:
    await zoned(hass)
    await night(hass, freezer)
    await change(hass, SHED_DOOR, "on")
    await change(hass, WINDOW, "on")
    assert states(hass) == ["triggered", "armed_away", "triggered"]
    calls["siren.turn_off"].clear()
    await do(hass, "alarm_disarm")
    assert states(hass) == ["disarmed", "armed_away", "triggered"]
    assert not calls["siren.turn_off"]
    await do(hass, "alarm_disarm", SHED)
    assert calls["siren.turn_off"]
    # Two alarms, two notifications.
    tags = {x.data["data"]["tag"] for x in calls["notify.mobile_app_phone"]}
    assert {"kiai_alarm", "kiai_alarm_shed"} <= tags


async def test_each_zone_keeps_its_own_time(
    hass: HomeAssistant, calls, freezer
) -> None:
    await zoned(hass)
    await night(hass, freezer)
    await change(hass, LAB_DOOR, "on")
    assert states(hass) == ["armed_night", "pending", "armed_away"]
    await forward(hass, freezer, 10)
    await change(hass, FRONT, "on")
    assert states(hass) == ["pending", "pending", "armed_away"]
    await forward(hass, freezer, 11)
    assert states(hass) == ["pending", "triggered", "armed_away"]
    await forward(hass, freezer, 10)
    assert states(hass) == ["triggered", "triggered", "armed_away"]


async def test_refusal_arms_nothing(hass: HomeAssistant, calls) -> None:
    await zoned(hass)
    await change(hass, SHED_DOOR, "on")
    assert state(hass, "binary_sensor.kiai_ready_to_arm") == "off"
    with pytest.raises(ServiceValidationError) as err:
        await do(hass, "alarm_arm_night")
    details = err.value.translation_placeholders["details"]
    assert details.startswith("Shed: shed door is open")
    assert states(hass) == ["disarmed"] * 3
    await hass.services.async_call(
        c.DOMAIN, "arm", {"mode": "night", "force": True}, blocking=True
    )
    assert states(hass) == ["armed_night", "arming", "arming"]


async def test_arm_one_zone(hass: HomeAssistant, calls) -> None:
    await zoned(hass)
    arm = {"mode": "home", "panel": LAB}
    await hass.services.async_call(c.DOMAIN, "arm", arm, blocking=True)
    assert states(hass) == ["disarmed", "armed_home", "disarmed"]
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            c.DOMAIN, "arm", {"mode": "home", "panel": FRONT}, blocking=True
        )


async def test_no_gap_between_away_and_vacation(
    hass: HomeAssistant, calls, freezer
) -> None:
    await zoned(hass)
    await night(hass, freezer)
    await do(hass, "alarm_arm_vacation")
    # Empty zones have nobody to wait for, so they are guarded throughout.
    assert states(hass) == ["arming", "armed_vacation", "armed_vacation"]


async def test_leaving_time_is_kept_when_the_mode_changes(
    hass: HomeAssistant, calls, freezer
) -> None:
    await zoned(hass)
    await do(hass, "alarm_arm_night")
    await do(hass, "alarm_arm_vacation")
    assert states(hass) == ["arming", "arming", "arming"]


async def test_limited_pin(hass: HomeAssistant, calls, freezer) -> None:
    codes = [make_code("Owner", "1111"), make_code("Helper", "2222", ["lab"])]
    follow = {"when_disarmed": "disarm", "when_home": "home"}
    await zoned(hass, codes=codes, lab=follow, shed=follow)
    await night(hass, freezer)
    with pytest.raises(ServiceValidationError) as err:
        await do(hass, "alarm_disarm", code="2222")
    assert err.value.translation_key == "wrong_zone"
    assert states(hass) == ["armed_night", "armed_away", "armed_away"]
    await do(hass, "alarm_disarm", LAB, code="2222")
    assert states(hass) == ["armed_night", "disarmed", "armed_away"]
    await do(hass, "alarm_disarm", code="1111")
    assert states(hass) == ["disarmed"] * 3


async def test_house_pin_cannot_lower_other_zones(
    hass: HomeAssistant, calls, freezer
) -> None:
    codes = [make_code("Owner", "1111"), make_code("Guest", "2222", ["main"])]
    follow = {"when_disarmed": "disarm", "when_home": "home"}
    await zoned(hass, codes=codes, lab=follow)
    await night(hass, freezer)
    await do(hass, "alarm_disarm", code="2222")
    assert states(hass) == ["disarmed", "armed_away", "armed_away"]
    # Arming takes no PIN, so it must not lower the lab either.
    await do(hass, "alarm_arm_home")
    assert states(hass) == ["armed_home", "armed_away", "armed_away"]
    await do(hass, "alarm_arm_night", code="1111")
    await do(hass, "alarm_arm_home", code="1111")
    assert states(hass) == ["armed_home", "armed_home", "armed_away"]


async def test_restart_keeps_every_zone(hass: HomeAssistant, calls, freezer) -> None:
    entry = await zoned(hass)
    await night(hass, freezer)
    await do(hass, "alarm_disarm", LAB)
    await change(hass, SHED_DOOR, "on")
    calls["siren.turn_on"].clear()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    assert states(hass) == ["armed_night", "disarmed", "triggered"]
    assert calls["siren.turn_on"]


async def test_new_zone_is_not_left_unguarded(
    hass: HomeAssistant, calls, freezer
) -> None:
    entry = await zoned(hass)
    zones = entry.options[c.CONF_ZONES]
    options = {**entry.options, c.CONF_ZONES: []}
    hass.config_entries.async_update_entry(entry, options=options)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(LAB) is None
    assert er.async_get(hass).async_get(LAB) is None
    await do(hass, "alarm_arm_night")

    options = {**entry.options, c.CONF_ZONES: zones}
    hass.config_entries.async_update_entry(entry, options=options)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert states(hass) == ["armed_night", "armed_away", "armed_away"]
    await change(hass, SHED_DOOR, "on")
    assert states(hass) == ["armed_night", "armed_away", "triggered"]


async def test_moving_a_sensor_to_another_area(
    hass: HomeAssistant, calls, freezer
) -> None:
    await zoned(hass)
    await night(hass, freezer)
    place(hass, SHED_DOOR, "Lab")
    await hass.async_block_till_done()
    await settle(hass)
    assert states(hass) == ["armed_night", "armed_away", "armed_away"]
    await change(hass, SHED_DOOR, "on")
    assert states(hass) == ["armed_night", "triggered", "armed_away"]


async def test_leaving_arms_a_zone_that_was_disarmed(
    hass: HomeAssistant, calls, freezer
) -> None:
    hass.states.async_set("person.a", "home")
    await zoned(hass, persons=["person.a"], presence_action="arm")
    await night(hass, freezer)
    await do(hass, "alarm_disarm", LAB)
    await change(hass, "person.a", "not_home")
    await forward(hass, freezer, 301)
    assert states(hass) == ["armed_night", "arming", "armed_away"]


async def test_leaving_arms_everything(hass: HomeAssistant, calls, freezer) -> None:
    hass.states.async_set("person.a", "home")
    await zoned(hass, persons=["person.a"], presence_action="arm")
    await change(hass, "person.a", "not_home")
    await forward(hass, freezer, 301)
    await forward(hass, freezer, 31)
    assert states(hass) == ["armed_away"] * 3
    assert len(calls["notify.mobile_app_phone"]) == 1


async def test_test_mode_needs_every_zone_disarmed(hass: HomeAssistant, calls) -> None:
    entry = await zoned(hass)
    await do(hass, "alarm_arm_home", LAB)
    with pytest.raises(ServiceValidationError):
        entry.runtime_data.async_set_test_mode(True)


async def test_test_mode_takes_a_full_pin(hass: HomeAssistant, calls) -> None:
    codes = [make_code("Owner", "1234"), make_code("Lab", "5678", ["main", "lab"])]
    entry = await zoned(hass, codes=codes)
    hub = entry.runtime_data

    async def test_mode(on, **data):
        await hass.services.async_call(
            "kiai", "set_test_mode", {"enabled": on, **data}, blocking=True
        )

    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": "switch.kiai_test_mode"}, blocking=True
        )
    assert raised.value.translation_key == "test_mode_code"
    for data, error in (
        ({}, "test_mode_code"),
        ({"code": "0000"}, "wrong_code"),
        ({"code": "5678"}, "wrong_zone"),
    ):
        with pytest.raises(ServiceValidationError) as raised:
            await test_mode(True, **data)
        assert raised.value.translation_key == error
        assert not hub.test_mode
    await test_mode(True, code="1234")
    assert hub.test_mode
    # Going live only makes the house safer, so it never takes a PIN.
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.kiai_test_mode"}, blocking=True
    )
    assert not hub.test_mode


async def test_dashboard_tells_the_truth(hass: HomeAssistant, calls, freezer) -> None:
    text = (Path(__file__).parent.parent / "docs/dashboard.yaml").read_text("utf-8")
    cards = [
        card["content"]
        for view in yaml.safe_load(text)["views"]
        for section in view["sections"]
        for card in section["cards"]
        if card["type"] == "markdown" and "kiai_ready_to_arm" in card["content"]
    ]
    assert len(cards) == 4
    assert len(set(cards)) == 1

    def shows():
        return Template(cards[0], hass).async_render(parse_result=False, strict=True)

    leak = "binary_sensor.leak"
    entry = await zoned(hass)
    assert "Everything is closed." in shows()
    await change(hass, leak, "on")
    assert "<b>binary_sensor.leak</b></font><br>Since" in shows()
    assert "Everything" not in shows()
    await change(hass, leak, "off")

    await do(hass, "alarm_arm_night")
    assert "House is armed. <b>Lab, Shed</b> will be too at" in shows()
    assert "protected" not in shows()
    await forward(hass, freezer, 31)
    assert "Everything is protected." in shows()

    await do(hass, "alarm_disarm")
    assert "Still armed: <b>Lab, Shed</b>" in shows()
    assert "closed" not in shows()

    await change(hass, SHED_DOOR, "on")
    assert "Disarm Shed to stop it." in shows()
    await do(hass, "alarm_disarm", SHED)
    assert "Open: <b>binary_sensor.shed_door" in shows()

    # A refusal stays on screen, with what is in the way.
    with pytest.raises(ServiceValidationError):
        await do(hass, "alarm_arm_night")
    assert "Not armed (House: night). In the way: <b>shed door</b>" in shows()

    # A door that was skipped is not protected, even during the exit delay.
    await hass.services.async_call(
        "kiai", "arm", {"mode": "away", "force": True}, blocking=True
    )
    assert "Not protected: <b>binary_sensor.shed_door" in shows()

    for panel in (PANEL, LAB, SHED):
        await do(hass, "alarm_disarm", panel)
    await change(hass, SHED_DOOR, "off")
    entry.runtime_data.async_set_test_mode(True)
    await do(hass, "alarm_arm_night")
    await forward(hass, freezer, 31)
    assert "only as a test" in shows()
    assert "House is armed" not in shows()
    await change(hass, FRONT, "on")
    assert f"<b>{FRONT} opened</b></font>" in shows()
    assert "This is a test" in shows()
    assert "Disarm the house by" in shows()

    # Names cannot add markup of their own.
    hass.states.async_set(FRONT, "on", {"friendly_name": "<img src=x> ![y](z)"})
    assert "<img" not in shows()
    assert "![y](z)" not in shows()
    assert "img src=x" in shows()


async def test_activity_joins_zones(hass: HomeAssistant, calls) -> None:
    text = (Path(__file__).parent.parent / "docs/dashboard.yaml").read_text("utf-8")
    entry = await zoned(hass)
    for zone in entry.runtime_data.zones:
        entry.runtime_data._record(
            "disarmed", f"{zone.name}: Disarmed by Sam", None, zone
        )
    # Versions before zones did not save one.
    del entry.runtime_data.log[-1]["zone"]
    entry.runtime_data.log.append({**entry.runtime_data.log[-1], "message": "Old"})
    entry.runtime_data._publish()
    await hass.async_block_till_done()
    card = next(
        card["content"]
        for card in yaml.safe_load(text)["views"][0]["sections"][2]["cards"]
        if card["type"] == "markdown"
    )
    # Strict, like the dashboard.
    shown = Template(card, hass).async_render(parse_result=False, strict=True)
    assert "| House, Lab, Shed: Disarmed by Sam |" in shown
    assert "| Old |" in shown


async def test_arm_anyway(hass: HomeAssistant, calls, freezer) -> None:
    button = "button.kiai_arm_anyway"
    entry = await zoned(hass)

    async def press() -> None:
        await hass.services.async_call(
            "button", "press", {"entity_id": button}, blocking=True
        )

    async def refused(service: str, panel: str = PANEL) -> str:
        with pytest.raises(ServiceValidationError):
            await do(hass, service, panel)
        await hass.async_block_till_done()
        return hass.states.get(button).attributes["summary"]

    assert state(hass, button) == "unavailable"
    ready = "binary_sensor.kiai_ready_to_arm"
    assert hass.states.get(ready).attributes["summary"] == "Every mode"

    await change(hass, FRONT, "on")
    # You can leave through an open front door, so only two modes are blocked.
    assert hass.states.get(ready).attributes["summary"] == "Away, vacation"
    assert await refused("alarm_arm_night") == "House: night, without front"
    await press()
    await hass.async_block_till_done()
    assert state(hass, PANEL) == "armed_night"
    assert state(hass, button) == "unavailable"
    await do(hass, "alarm_disarm")
    with pytest.raises(ServiceValidationError):
        await entry.runtime_data.async_arm_anyway(None, None)

    # Closing the door withdraws the offer, and so does waiting.
    await refused("alarm_arm_home")
    await change(hass, FRONT, "off")
    assert state(hass, button) == "unavailable"
    await change(hass, FRONT, "on")
    await refused("alarm_arm_home")
    await forward(hass, freezer, 121)
    assert state(hass, button) == "unavailable"

    # It works for a zone too.
    await do(hass, "alarm_disarm", SHED)
    await change(hass, SHED_DOOR, "on")
    assert (await refused("alarm_arm_home", SHED)).startswith("Shed: home, without")
    await press()
    assert state(hass, SHED) == "armed_home"
    assert state(hass, PANEL) == "disarmed"


async def test_privacy_is_per_zone(hass: HomeAssistant, calls, freezer) -> None:
    place(hass, "switch.lab_privacy", "Lab")
    for name in ("house_privacy", "lab_privacy"):
        hass.states.async_set(f"switch.{name}", "off")
    switches = ["switch.house_privacy", "switch.lab_privacy"]
    entry = await zoned(hass, live=False, privacy_switches=switches)
    for name in ("turn_on", "turn_off"):
        calls[f"switch.{name}"] = async_mock_service(hass, "switch", name)
    entry.runtime_data.async_set_test_mode(False)
    await night(hass, freezer)
    # Asleep in the house, but the lab cameras are watching.
    assert calls["switch.turn_on"][-1].data["entity_id"] == ["switch.house_privacy"]
    off = [x.data["entity_id"] for x in calls["switch.turn_off"]]
    assert off == [["switch.lab_privacy"]]


async def test_zone_screens(hass: HomeAssistant, calls) -> None:
    entry = await zoned(hass, live=False)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, c.CONF_ZONES: []}
    )
    lab, shed = (ar.async_get(hass).async_get_area_by_name(x) for x in ("Lab", "Shed"))
    empty = ar.async_get(hass).async_create("Empty")
    flow = hass.config_entries.options

    async def screen(step, *inputs):
        result = await flow.async_init(entry.entry_id)
        menu = "zones" if "zone" in step else "codes"
        for choice in (menu, step):
            result = await flow.async_configure(
                result["flow_id"], {"next_step_id": choice}
            )
        for values in inputs:
            assert result["type"] is FlowResultType.FORM
            result = await flow.async_configure(result["flow_id"], values)
        await hass.async_block_till_done()
        return result

    follow = {k: v for k, v in c.ZONE_DEFAULTS.items() if k != "areas"}
    for name, areas, error in (
        ("House", [lab.id], {"name": "bad_name"}),
        ("Lab", [], {"areas": "no_sensors_there"}),
        ("Lab", [empty.id], {"areas": "no_sensors_there"}),
    ):
        bad = await screen("add_zone", {"name": name, "areas": areas, **follow})
        assert bad["errors"] == error
    done = await screen("add_zone", {"name": "Lab", "areas": [lab.id], **follow})
    assert (done["type"], done["step_id"]) == (FlowResultType.MENU, "zones")
    # The menu stays open and says once that it was saved.
    assert "Saved" in done["description_placeholders"]["saved"]
    back = await flow.async_configure(done["flow_id"], {"next_step_id": "init"})
    assert back["description_placeholders"]["saved"] == ""
    assert back["description_placeholders"]["zones"] == "1"
    assert [z["name"] for z in entry.options[c.CONF_ZONES]] == ["Lab"]
    assert state(hass, LAB) == "disarmed"
    bad = await screen("add_zone", {"name": "Shed", "areas": [lab.id], **follow})
    assert bad["errors"] == {"areas": "area_taken"}

    changed = {"name": "Workshop", "areas": [lab.id, shed.id], **follow}
    await screen("edit_zone", {"zone": "lab"}, changed)
    assert hass.states.get(LAB).name == "Kiaʻi Workshop"

    pin = {"name": "Helper", "pin": "2222", "zones": ["lab"]}
    assert (await screen("add_code", pin))["errors"] == {"base": "need_full_pin"}
    await screen("add_code", {"name": "Owner", "pin": "1111"})
    assert (await screen("add_code", pin))["type"] is FlowResultType.MENU
    # Nothing is ticked beforehand, and removing nothing is an error.
    for step, key in (("remove_code", "names"), ("remove_zone", "zones")):
        form = await screen(step)
        field = next(k for k in form["data_schema"].schema if k == key)
        assert isinstance(field, vol.Optional)
        assert not field.description
        assert (await screen(step, {}))["errors"] == {key: "pick_one"}

    bad = await screen("change_code", {"name": "Helper", "pin": "1111"})
    assert bad["errors"] == {"pin": "pin_in_use"}
    await screen("change_code", {"name": "Helper", "pin": "3333"})
    codes = entry.options[c.CONF_CODES]
    assert [x["name"] for x in codes] == ["Owner", "Helper"]
    assert codes[1]["zones"] == ["lab"]
    assert match_code(codes, "3333") == "Helper"
    assert match_code(codes, "2222") is None

    bad = await screen("remove_code", {"names": ["Owner"]})
    assert bad["errors"] == {"base": "keep_full_pin"}

    await screen("remove_zone", {"zones": ["lab"]})
    assert hass.states.get(LAB) is None
    # A PIN for a zone that is gone must not start working everywhere.
    await do(hass, "alarm_arm_home")
    with pytest.raises(ServiceValidationError):
        await do(hass, "alarm_disarm", code="3333")
    await do(hass, "alarm_disarm", code="1111")
