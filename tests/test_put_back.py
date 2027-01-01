"""Speakers and lights go back to how they were, whatever happens meanwhile."""

import copy
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.kiai.responder import Responder

from .test_integration import OUTPUTS, change, do, settle, setup, state

NEST = "media_player.nest"
LAMP = "light.lamp"
LOOK = {"brightness": 90, "color_mode": "hs", "hs_color": [30, 40]}


@pytest.fixture
def home(hass: HomeAssistant, hass_storage, calls):
    """A house whose devices really change, and that can lose power."""
    return Home(hass, hass_storage, calls)


class Home:
    def __init__(self, hass, storage, calls) -> None:
        self.hass, self.storage, self.calls = hass, storage, calls

    async def start(self):
        self.entry = await setup(self.hass, **OUTPUTS)
        self.key = f"kiai.{self.entry.entry_id}"
        self.hass.states.async_set(LAMP, "on", {**LOOK, "friendly_name": "Lamp"})
        await do(self.hass, "alarm_trigger")

    def loud(self):
        """Show what the alarm did to the devices."""
        self.hass.states.async_set(NEST, "playing", {"volume_level": 0.8})
        self.hass.states.async_set(LAMP, "off")

    async def crash(self, *, offline=()):
        """Lose power: nothing is put back, and the devices stay as they are."""
        saved = copy.deepcopy(self.storage[self.key])
        await self.hass.config_entries.async_unload(self.entry.entry_id)
        await settle(self.hass)
        self.storage[self.key] = saved
        self.loud()
        for entity_id in offline:
            self.hass.states.async_set(entity_id, "unavailable")
        for made in self.calls.values():
            made.clear()
        assert await self.hass.config_entries.async_setup(self.entry.entry_id)
        await settle(self.hass)

    def volume(self):
        return self.calls["media_player.volume_set"][-1].data["volume_level"]

    def lights(self):
        return [x.data["entities"] for x in self.calls["scene.apply"]]


async def test_restart_during_an_alarm(hass: HomeAssistant, home) -> None:
    await home.start()
    await home.crash()
    assert state(hass) == "triggered"
    assert home.volume() == 0.8
    await home.crash()  # and once more
    await do(hass, "alarm_disarm")
    assert home.volume() == 0.3
    assert home.lights() == [{LAMP: {"state": "on", **LOOK}}]
    assert home.storage[home.key]["data"]["before"] == {}


async def test_alarm_ended_while_down(hass: HomeAssistant, home, freezer) -> None:
    await home.start()
    freezer.tick(400)
    await home.crash()
    assert state(hass) == "disarmed"
    assert home.volume() == 0.3
    assert home.lights() == [{LAMP: {"state": "on", **LOOK}}]


async def test_offline_speaker_is_put_back_when_it_returns(
    hass: HomeAssistant, home, freezer
) -> None:
    await home.start()
    freezer.tick(400)
    await home.crash(offline=[NEST])
    assert home.lights()
    assert not home.calls["media_player.volume_set"]
    # Still remembered after another restart.
    await home.crash(offline=[NEST])
    assert not home.calls["media_player.volume_set"]

    hass.states.async_set(NEST, "idle", {"volume_level": 0.8})
    await settle(hass)
    assert home.volume() == 0.3
    assert home.storage[home.key]["data"]["before"] == {}
    # Only once: after that the volume is yours again.
    home.calls["media_player.volume_set"].clear()
    await change(hass, NEST, "unavailable")
    hass.states.async_set(NEST, "idle", {"volume_level": 0.5})
    await settle(hass)
    assert not home.calls["media_player.volume_set"]


async def test_speaker_returning_mid_alarm_waits_for_the_end(
    hass: HomeAssistant, home, freezer
) -> None:
    await home.start()
    freezer.tick(400)
    await home.crash(offline=[NEST])
    await do(hass, "alarm_trigger")
    hass.states.async_set(NEST, "idle", {"volume_level": 0.8})
    await settle(hass)
    assert not any(
        x.data["volume_level"] == 0.3 for x in home.calls["media_player.volume_set"]
    )
    await do(hass, "alarm_disarm")
    assert home.volume() == 0.3


async def test_saved_before_anything_changes(hass: HomeAssistant, home) -> None:
    order = []
    store = "custom_components.kiai.hub.Hub.async_save"

    async def save(hub):
        order.append(("saved", sorted(hub.responder.dump())))

    def volume(call):
        order.append(("volume", call.data["volume_level"]))

    entry = await setup(hass, **OUTPUTS)
    hass.services.async_register("media_player", "volume_set", volume)
    with patch(store, save):
        await do(hass, "alarm_trigger")
        loud = order.index(("volume", 0.8))
        assert any(kind == "saved" and NEST in what for kind, what in order[:loud])
        await do(hass, "alarm_disarm")
    assert not entry.runtime_data.responder.owes


async def test_full_disk_does_not_stop_the_alarm(
    hass: HomeAssistant, home, calls
) -> None:
    await setup(hass, **OUTPUTS)
    remember = Responder._remember

    async def broken(self, before):
        with patch.object(self.hub, "async_save", side_effect=OSError("disk full")):
            await remember(self, before)

    with patch.object(Responder, "_remember", broken):
        await do(hass, "alarm_trigger")
    assert calls["siren.turn_on"]
    assert calls["tts.speak"]
    assert calls["light.turn_on"]
    await do(hass, "alarm_disarm")
    assert home.volume() == 0.3


async def test_state_saved_by_an_older_version(hass: HomeAssistant, home) -> None:
    await home.start()
    for key in ("before", "buttons", "silenced"):
        home.storage[home.key]["data"].pop(key)
    await home.crash()
    assert state(hass) == "triggered"
    assert home.calls["siren.turn_on"]
