"""Kiaʻi says afterwards that it was off."""

import copy
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)

from custom_components.kiai import const as c
from custom_components.kiai.outage import clock, span

from .test_integration import FRONT, KITCHEN, WINDOW, change, do, forward, settle, setup

PHONE = {c.CONF_NOTIFY: ["mobile_app_phone"]}
ONLINE = "custom_components.kiai.outage.Outage._online"


@pytest.fixture
def house(hass: HomeAssistant, hass_storage, calls, freezer):
    return House(hass, hass_storage, calls, freezer)


class House:
    """A house that can lose power."""

    def __init__(self, hass, storage, calls, freezer) -> None:
        self.hass, self.storage, self.freezer = hass, storage, freezer
        self.sent = calls["notify.mobile_app_phone"]

    async def start(self, **options):
        self.freezer.move_to("2026-12-31 20:10:00+00:00")
        await self.hass.config.async_set_time_zone("Pacific/Honolulu")
        self.entry = await setup(self.hass, **{**PHONE, **options})
        self.key = f"kiai.{self.entry.entry_id}.alive"

    async def off(self, minutes, *, clean=False, **changes):
        """Go off for a while. Sensors may change meanwhile."""
        keys = [k for k in self.storage if k.startswith("kiai.")]
        if clean:
            self.hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
            await settle(self.hass)
        saved = {k: copy.deepcopy(self.storage[k]) for k in keys}
        await self.hass.config_entries.async_unload(self.entry.entry_id)
        await settle(self.hass)
        self.storage.update(saved)
        self.sent.clear()
        self.freezer.tick(timedelta(minutes=minutes))
        for name, value in changes.items():
            self.hass.states.async_set(f"binary_sensor.{name}", value)
        assert await self.hass.config_entries.async_setup(self.entry.entry_id)
        await settle(self.hass)

    async def settle(self):
        await forward(self.hass, self.freezer, 61)

    def reports(self):
        return [
            x.data for x in self.sent if x.data.get("title") == "Back after an outage"
        ]

    def log(self):
        return [x for x in self.entry.runtime_data.log if x["kind"] == "outage"]


async def test_power_cut(hass: HomeAssistant, house) -> None:
    await house.start()
    await house.off(35, window="on")
    assert not house.reports()  # sensors and clock first
    await house.settle()
    (report,) = house.reports()
    assert "from 10:10 AM to 10:45 AM (35 min)" in report["message"]
    assert "power cut or a crash" in report["message"]
    assert "The alarm is disarmed." in report["message"]
    assert "Open now, closed before: window." in report["message"]
    assert report["data"]["priority"] == "high"  # something opened
    (item,) = house.log()
    assert "10:10 AM" in item["message"]
    # Once.
    await house.settle()
    await house.settle()
    assert len(house.reports()) == 1
    assert not house.storage[house.key]["data"]["reports"]


async def test_open_all_along_is_not_news(hass: HomeAssistant, house) -> None:
    await house.start()
    await change(hass, WINDOW, "on")
    await forward(hass, house.freezer, 60)
    await house.off(35, kitchen="on")
    await house.settle()
    (report,) = house.reports()
    assert "Still open: window." in report["message"]
    assert "closed before" not in report["message"]
    assert "kitchen" not in report["message"]  # movement is not a door
    assert "priority" not in report["data"]


async def test_short_restart_is_not_an_outage(hass: HomeAssistant, house) -> None:
    await house.start()
    await house.off(3, clean=True)
    await house.settle()
    assert not house.reports()
    assert not house.log()


async def test_long_shutdown_is(hass: HomeAssistant, house) -> None:
    await house.start()
    await do(hass, "alarm_arm_night")
    await house.off(26 * 60, clean=True)
    await house.settle()
    (report,) = house.reports()
    assert "from Dec 31, 10:10 AM to 12:10 PM (1 d 2 h)" in report["message"]
    assert "Home Assistant was shut down." in report["message"]
    assert "The alarm is armed (night)." in report["message"]
    assert report["data"]["priority"] == "high"


async def test_short_crash_is_reported(hass: HomeAssistant, house) -> None:
    await house.start()
    await house.off(2)
    await house.settle()
    assert "(2 min)" in house.reports()[0]["message"]


async def test_crash_of_a_moment(hass: HomeAssistant, house) -> None:
    await house.start()
    await house.off(0.2)
    await house.settle()
    assert "off for a moment at 10:10 AM." in house.reports()[0]["message"]


async def test_first_start_and_reload_say_nothing(hass: HomeAssistant, house) -> None:
    await house.start()
    await house.settle()
    await hass.config_entries.async_reload(house.entry.entry_id)
    await house.settle()
    assert not house.reports()
    assert not house.log()


async def test_waits_for_the_internet(hass: HomeAssistant, house) -> None:
    await house.start()
    with patch(ONLINE, return_value=False):
        await house.off(35)
        for _ in range(20):
            await house.settle()
        assert house.log()  # the dashboard knows already
        assert not house.reports()
        # Power goes again before the internet is back.
        await house.off(5)
        await house.settle()
        assert not house.reports()
    await house.settle()
    (report,) = house.reports()
    assert report["message"].count("Kiaʻi was off from") == 2
    assert "(35 min)" in report["message"]


async def test_cut_again_before_it_could_tell(hass: HomeAssistant, house) -> None:
    await house.start()
    await house.off(35)
    await house.off(5)
    await house.settle()
    (report,) = house.reports()
    assert report["message"].count("Kiaʻi was off from") == 1
    assert "from 10:10 AM to 10:50 AM (40 min)" in report["message"]


async def test_clock_that_is_set_late(hass: HomeAssistant, house) -> None:
    """A computer without a clock battery starts where it stopped."""
    await house.start()
    with patch("custom_components.kiai.outage.time.monotonic", return_value=5):
        await house.off(0)
    with patch("custom_components.kiai.outage.time.monotonic", return_value=66):
        house.freezer.tick(timedelta(minutes=35))
        await house.settle()
    (report,) = house.reports()
    assert "from 10:10 AM to 10:45 AM (35 min)" in report["message"]


async def test_gives_up_on_a_broken_phone(hass: HomeAssistant, house) -> None:
    await house.start()
    broken = async_mock_service(
        hass, "notify", "mobile_app_phone", raise_exception=ValueError("gone")
    )
    await house.off(35)
    for _ in range(15):
        await house.settle()
    assert len(broken) == 10


async def test_not_held_back_by_test_mode(hass: HomeAssistant, house) -> None:
    await house.start()
    house.entry.runtime_data.async_set_test_mode(True)
    await settle(hass)
    await house.off(35)
    await house.settle()
    assert len(house.reports()) == 1


async def test_checks_the_phones_own_server(hass: HomeAssistant, house) -> None:
    await house.start()
    online = house.entry.runtime_data.outage._online
    assert await online()  # no phone app, so nothing to check
    url = "https://push.example.com/send"
    MockConfigEntry(
        domain="mobile_app", data={"app_data": {"push_url": url}}
    ).add_to_hass(hass)
    target = "custom_components.kiai.outage.asyncio.open_connection"
    with patch(target, side_effect=OSError) as connect:
        assert not await online()
    connect.assert_called_once_with("push.example.com", 443)


async def test_damaged_file_does_not_stop_the_alarm(
    hass: HomeAssistant, house, hass_storage
) -> None:
    await house.start()
    hass_storage[house.key]["data"] = ["nonsense"]
    saved = copy.deepcopy(hass_storage[house.key])
    await hass.config_entries.async_unload(house.entry.entry_id)
    hass_storage[house.key] = saved
    assert await hass.config_entries.async_setup(house.entry.entry_id)
    await change(hass, FRONT, "off")
    await change(hass, KITCHEN, "off")
    await do(hass, "alarm_arm_night")
    assert hass.states.get("alarm_control_panel.kiai").state == "armed_night"


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (20, "1 min"),
        (3540, "59 min"),
        (3600, "1 h"),
        (4620, "1 h 17 min"),
        (86400, "1 d"),
        (180000, "2 d 2 h"),
    ],
)
def test_span(seconds, text) -> None:
    assert span(seconds) == text


def test_clock_shows_the_date_when_it_matters(freezer) -> None:
    freezer.move_to("2026-12-31 12:00:00+00:00")
    assert ", " in clock(0)
