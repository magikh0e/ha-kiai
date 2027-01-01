"""Saved pictures can be looked back on."""

import time
from http import HTTPStatus
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.components.media_player import BrowseError
from homeassistant.components.media_source import (
    Unresolvable,
    async_browse_media,
    async_resolve_media,
)
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.kiai import const as c

from .test_integration import (
    FRONT,
    KITCHEN,
    OUTPUTS,
    change,
    do,
    forward,
    settle,
    setup,
    state,
)

SENSOR = "sensor.kiai_pictures"
ROOT = "media-source://kiai"


class Image:
    content = b"jpeg"


@pytest.fixture
async def house(hass: HomeAssistant, calls, tmp_path):
    hass.config.config_dir = str(tmp_path)
    await async_setup_component(hass, "media_source", {})
    hass.states.async_set("camera.hall", "idle", {"friendly_name": "Hall camera"})
    with (
        patch("custom_components.kiai.evidence.async_get_image", return_value=Image()),
        patch("custom_components.kiai.evidence.SHOT_GAP", 0),
    ):
        yield await setup(hass, **OUTPUTS, **{c.CONF_CAMERAS: ["camera.hall"]})


def latest(hass):
    return hass.states.get(SENSOR).attributes["latest"]


def file(hass, name=""):
    return Path(hass.config.path(c.EVIDENCE_DIR), name)


def on_disk(hass):
    return sorted(p.name for p in file(hass).glob("*"))


async def test_break_in_is_one_occasion(
    hass: HomeAssistant, house, freezer, hass_client_no_auth
) -> None:
    assert state(hass, SENSOR) == "0"
    await do(hass, "alarm_arm_night")
    await change(hass, FRONT, "on")
    await wait_for(hass, 3)
    assert latest(hass)[0]["message"] == "front opened, entry delay started"
    await forward(hass, freezer, 21)
    await wait_for(hass, 6)
    (moment,) = latest(hass)
    assert moment["kind"] == "triggered"
    assert moment["message"] == "Alarm: front"
    assert moment["count"] == 6

    # The link works for a browser that sends no login, and only as signed.
    anyone = await hass_client_no_auth()
    response = await anyone.get(moment["image"])
    assert response.status == HTTPStatus.OK
    response = await anyone.get(moment["image"].split("?")[0])
    assert response.status == HTTPStatus.UNAUTHORIZED

    # The next alarm is another occasion.
    await do(hass, "alarm_disarm")
    await do(hass, "alarm_trigger")
    await wait_for(hass, 9)
    assert len(latest(hass)) == 2
    assert latest(hass)[0]["message"].startswith("Alarm: Panic")


async def wait_for(hass, count):
    for _ in range(200):
        if state(hass, SENSOR) == str(count):
            return
        # A timer would never fire while the clock is frozen.
        await hass.async_add_executor_job(time.sleep, 0.01)
        await settle(hass)
    assert state(hass, SENSOR) == str(count)


async def test_coming_home_leaves_nothing(hass: HomeAssistant, house) -> None:
    await do(hass, "alarm_arm_night")
    await change(hass, FRONT, "on")
    await wait_for(hass, 3)
    await do(hass, "alarm_disarm")
    await wait_for(hass, 0)
    assert latest(hass) == []
    assert on_disk(hass) == []


async def test_media_page(hass: HomeAssistant, house) -> None:
    await do(hass, "alarm_trigger")
    await wait_for(hass, 3)
    stray = "20261231_101010_000001_hall.jpg"
    file(hass, stray).write_bytes(b"old")

    root = await async_browse_media(hass, ROOT)
    assert root.title == "Kiaʻi"
    alarm, other = root.children
    assert "Alarm: Panic" in alarm.title
    assert other.title == "Other pictures"
    folder = await async_browse_media(hass, alarm.media_content_id)
    assert len(folder.children) == 3
    assert folder.children[0].title.endswith("M Hall camera")
    media = await async_resolve_media(hass, folder.children[0].media_content_id, None)
    assert media.mime_type == "image/jpeg"
    assert media.url == folder.children[0].thumbnail
    (old,) = (await async_browse_media(hass, other.media_content_id)).children
    assert old.title == "10:10:10 AM Hall camera"

    for bad in ("../secrets.yaml", "nothing", "20261231_101010_000009_hall.jpg"):
        with pytest.raises(Unresolvable):
            await async_resolve_media(hass, f"{ROOT}/{bad}", None)
    with pytest.raises(BrowseError):
        await async_browse_media(hass, f"{ROOT}/nothing")
    await hass.config_entries.async_unload(house.entry_id)
    with pytest.raises(BrowseError):
        await async_browse_media(hass, ROOT)


async def test_survives_a_restart_and_expires(hass: HomeAssistant, house) -> None:
    await do(hass, "alarm_trigger")
    await wait_for(hass, 3)
    await do(hass, "alarm_disarm")
    await hass.config_entries.async_reload(house.entry_id)
    await settle(hass)
    assert latest(hass)[0]["message"].startswith("Alarm: Panic")

    # Deleted by hand.
    for name in on_disk(hass)[:2]:
        file(hass, name).unlink()
    await house.runtime_data.evidence.async_cleanup()
    await change(hass, KITCHEN, "on")
    assert latest(hass)[0]["count"] == 1

    house.runtime_data.evidence._days = -1
    await house.runtime_data.evidence.async_cleanup()
    await change(hass, KITCHEN, "off")
    assert latest(hass) == []
    assert on_disk(hass) == []


async def test_links_are_renewed_but_not_all_the_time(
    hass: HomeAssistant, house, freezer
) -> None:
    await do(hass, "alarm_trigger")
    await wait_for(hass, 3)
    first = latest(hass)[0]["image"]
    await forward(hass, freezer, 60)
    assert latest(hass)[0]["image"] == first
    await forward(hass, freezer, 3600)
    assert latest(hass)[0]["image"] != first


async def test_no_sensor_without_cameras(hass: HomeAssistant, calls) -> None:
    await setup(hass)
    assert hass.states.get(SENSOR) is None
