"""Everything the alarm does to the outside world."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine, Iterable, Sequence
from typing import TYPE_CHECKING, Any

from homeassistant.components import persistent_notification
from homeassistant.components.camera import CameraEntityFeature
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    CALLBACK_TYPE,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.core import Event as HAEvent
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.event import async_track_state_change_event

from . import const as c
from .engine import Event, Kind, State

if TYPE_CHECKING:
    from .hub import Hub, Zone

_LOGGER = logging.getLogger(__name__)

OUTAGE = "Back after an outage"
TEST_SCENE = "kiai_before_test"
TEST_FLASHES = 3
FLASH_GAP = 1.0
SPEAK_EVERY = 20
CALL_TIMEOUT = 15
SIREN_EVERY = 30
SAVE_TIMEOUT = 2
RED = [255, 0, 0]
LIGHT_LOOK = frozenset(
    {
        "brightness",
        "color_mode",
        "color_temp_kelvin",
        "effect",
        "hs_color",
        "rgb_color",
        "rgbw_color",
        "rgbww_color",
        "xy_color",
    }
)


class Responder:
    """Runs alerts, voice, lights and sirens.

    Every call is isolated: one broken speaker must not stop the siren.
    """

    def __init__(self, hass: HomeAssistant, hub: Hub) -> None:
        self.hass = hass
        self.hub = hub
        self._alarm: asyncio.Task[None] | None = None
        self._cleanup: asyncio.Task[None] | None = None
        # Speaker volumes, and lights as scene entities.
        self._before: dict[str, Any] = {}
        self._waiting: CALLBACK_TYPE | None = None

    @property
    def _o(self) -> dict[str, Any]:
        return self.hub.options

    # ---- plumbing --------------------------------------------------------

    async def _call(self, domain: str, service: str, data: dict[str, Any]) -> bool:
        try:
            async with asyncio.timeout(CALL_TIMEOUT):
                await self.hass.services.async_call(domain, service, data, True)
        except asyncio.CancelledError:
            if (task := asyncio.current_task()) and task.cancelling():
                raise  # we are being stopped, not the device
            _LOGGER.error("%s.%s was cancelled", domain, service)
            return False
        except Exception as err:  # noqa: BLE001 - nothing may stop the alarm
            _LOGGER.error("%s.%s failed: %r", domain, service, err)
            return False
        return True

    @callback
    def _spawn(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        return self.hass.async_create_background_task(coro, "kiai_response")

    def _usable(self, key: str) -> list[str]:
        return [
            entity_id
            for entity_id in self._o[key]
            if (state := self.hass.states.get(entity_id))
            and state.state != STATE_UNAVAILABLE
        ]

    @callback
    def _pretend(
        self,
        title: str,
        message: str,
        tag: str,
        level: str = "normal",
        buttons: Sequence[dict[str, Any]] = (),
    ) -> None:
        """Report instead of acting. Phones get it too, plainly marked."""
        persistent_notification.async_create(
            self.hass,
            f"{message}\n\nTest mode is on, so nothing was sounded or flashed.",
            title=f"Kiaʻi test: {title}",
            notification_id=f"kiai_test_{title}",
        )
        # Never critical: a test must not break through silent mode.
        self._spawn(
            self._push(
                f"TEST: {title}",
                message,
                tag=f"test_{tag}",
                level=level,
                buttons=buttons,
            )
        )

    # ---- phones ----------------------------------------------------------

    async def _push(
        self,
        title: str,
        message: str,
        *,
        tag: str,
        level: str = "normal",
        image: str | None = None,
        quiet: bool = False,
        buttons: Sequence[dict[str, Any]] = (),
    ) -> bool | None:
        """Send to every phone. `level` is normal, high or critical.

        Returns None if every phone failed. True is no proof that it arrived.
        """
        data: dict[str, Any] = {"tag": f"kiai_{tag}"}
        if buttons:
            data["actions"] = list(buttons)
        if dashboard := self._o[c.CONF_DASHBOARD]:
            # Tapping the alert opens the panel. iPhones read `url`.
            data |= {"url": dashboard, "clickAction": dashboard}
        if level != "normal":
            data |= {"ttl": 0, "priority": "high"}
        if quiet:
            # The picture that follows an alert should not ring twice.
            data |= {"alert_once": True, "push": {"sound": "none"}}
        elif level == "critical":
            data |= {
                "channel": "alarm_stream",
                "push": {"sound": {"name": "default", "critical": 1, "volume": 1.0}},
            }
        elif level == "high":
            data["push"] = {"interruption-level": "time-sensitive"}
        if image:
            data["image"] = image
        sent = await asyncio.gather(
            *(
                self._call(
                    "notify",
                    service,
                    {"title": title, "message": message, "data": data},
                )
                for service in self._o[c.CONF_NOTIFY]
            )
        )
        return True if any(sent) or not sent else None

    async def _clear(self, tag: str) -> None:
        """Take back an alert that no longer matters."""
        await asyncio.gather(
            *(
                self._call(
                    "notify",
                    service,
                    {"message": "clear_notification", "data": {"tag": f"kiai_{tag}"}},
                )
                for service in self._o[c.CONF_NOTIFY]
            )
        )

    @callback
    def state_lost(self) -> None:
        """Warn that the alarm came back disarmed. Not held back by test mode."""
        title, message = (
            "Alarm state lost",
            "Kiaʻi could not read its saved state, so it is disarmed. Check test "
            "mode, then arm it again.",
        )
        persistent_notification.async_create(
            self.hass, message, title=title, notification_id="kiai_state_lost"
        )
        self._spawn(self._push(title, message, tag="state_lost", level="high"))

    @callback
    def outage_noted(self, message: str) -> None:
        """Show an outage in Home Assistant, whether phones can be reached or not."""
        persistent_notification.async_create(
            self.hass, message, title=OUTAGE, notification_id="kiai_outage"
        )

    async def outage(self, message: str, *, urgent: bool) -> bool | None:
        """Tell the phones about an outage. It is real, so test mode is no matter."""
        return await self._push(
            OUTAGE, message, tag="outage", level="high" if urgent else "normal"
        )

    @callback
    def notice(
        self,
        title: str,
        message: str,
        *,
        level: str = "normal",
        buttons: Sequence[dict[str, Any]] = (),
    ) -> None:
        """Send a notification that is not about an intruder."""
        tag = title.lower().replace(" ", "_")
        if self.hub.test_mode:
            self._pretend(title, message, tag, buttons=buttons)
            return
        self._spawn(self._push(title, message, tag=tag, level=level, buttons=buttons))

    @callback
    def armed(self, zones: Iterable[Zone]) -> None:
        """Confirm arming to someone who only has the alert to go by."""
        found: dict[str, list[str]] = {}
        for zone in zones:
            text = f"Armed ({zone.engine.mode})."
            if zone.engine.state is State.ARMING:
                delay = f"{self._o[c.CONF_EXIT_DELAY]:g}"
                text = f"Arming ({zone.engine.mode}), leave within {delay} seconds."
            found.setdefault(text, []).append(zone.name)
        self.notice(
            "Alarm set",
            " ".join(
                f"{', '.join(names)}: {text}" if self.hub.split else text
                for text, names in found.items()
            ),
        )

    @callback
    def silenced(self, zones: Iterable[Zone], by: str) -> None:
        """Stop the noise, and tell every phone who did it."""
        self.alarm_stopped()
        for zone in zones:
            title, tag, _ = self._alert(zone, Event(Kind.TRIGGERED))
            inside = f" in {zone.name}" if self.hub.split else ""
            message = f"Silenced by {by}. The alarm{inside} is on until you disarm it."
            if self.hub.test_mode:
                self._pretend(title, message, tag)
            else:
                self._spawn(self._push(title, message, tag=tag))

    @property
    def _noisy(self) -> bool:
        """Return whether an alarm makes any noise or light to stop."""
        o = self._o
        return bool(
            o[c.CONF_SIRENS]
            or o[c.CONF_LIGHTS]
            or o[c.CONF_SATELLITES]
            or (o[c.CONF_SPEAKERS] and o[c.CONF_TTS])
        )

    def _buttons(self, zone: Zone, event: Event) -> list[dict[str, Any]]:
        """Return the buttons that make sense on an alert right now."""
        if zone.engine.state is State.TRIGGERED:
            if event.kind is Kind.HAZARD or self.hub.silenced or not self._noisy:
                return []
            return [self.hub.buttons.silence(zone)]
        if event.kind in (Kind.PENDING, Kind.UNCONFIRMED, Kind.VEHICLE):
            return [self.hub.buttons.panic(zone)]
        return []

    @callback
    def lockout(self) -> None:
        """Warn about repeated wrong codes."""
        title, message = "Wrong PINs", "Too many wrong PINs were entered."
        if self.hub.test_mode:
            self._pretend(title, message, "lockout")
            return
        self._spawn(self._push(title, message, tag="lockout", level="high"))

    @callback
    def evidence(self, zone: Zone, event: Event, message: str, name: str) -> None:
        """Follow an alert with its picture."""
        if self.hub.test_mode:
            return
        title, tag, level = self._alert(zone, event)
        if self.hub.silenced and zone.engine.state is State.TRIGGERED:
            # This replaces the alert that said so.
            message = f"{message}. Silenced, but on until you disarm it."
        self._spawn(
            self._push(
                title,
                message,
                tag=tag,
                level=level,
                image=self.hub.evidence.link(name),
                quiet=True,
                buttons=self._buttons(zone, event),
            )
        )

    @staticmethod
    def _alert(zone: Zone, event: Event) -> tuple[str, str, str]:
        # Alerts with the same tag replace each other, so each zone has its own.
        end = "" if zone.is_main else f"_{zone.id}"
        if event.kind in (Kind.TRIGGERED, Kind.ACTIVITY):
            return "ALARM", f"alarm{end}", "critical"
        if event.kind is Kind.PENDING:
            return "Disarm now", f"alarm{end}", "high"
        if event.kind is Kind.HAZARD:
            return "Hazard detected", f"hazard_{event.entity_id}", "critical"
        if event.kind is Kind.UNCONFIRMED:
            return "Movement detected", f"movement{end}", "high"
        if event.kind is Kind.VEHICLE:
            return "Vehicle alert", f"vehicle_{event.entity_id}", "high"
        return "Alarm", f"status{end}", "normal"

    # ---- engine events ---------------------------------------------------

    @callback
    def handle(self, zone: Zone, event: Event, message: str) -> None:
        """React to something the engine reported."""
        kind = event.kind
        if kind is Kind.TRIGGERED:
            self.alarm_started()
        elif (
            kind is Kind.REARMED
            or (kind is Kind.DISARMED and event.previous is State.TRIGGERED)
            # Another zone may still have an intruder in it.
        ) and not self.hub.sounding:
            self.alarm_stopped()

        tell = (
            kind
            in (
                Kind.PENDING,
                Kind.TRIGGERED,
                Kind.HAZARD,
                Kind.UNCONFIRMED,
                Kind.VEHICLE,
                Kind.LATE_OPEN,
                Kind.REARMED,
            )
            or (kind is Kind.ARMED and (event.skipped or event.by == "presence"))
            or (kind is Kind.DISARMED and event.previous is State.TRIGGERED)
        )
        title, tag, level = self._alert(zone, event)
        buttons = self._buttons(zone, event) if tell else []
        if kind is Kind.DISARMED and event.previous is State.PENDING:
            # Home in time: "Disarm now" has been dealt with.
            end = "" if zone.is_main else f"_{zone.id}"
            test = "test_" if self.hub.test_mode else ""
            self._spawn(self._clear(f"{test}alarm{end}"))
        if self.hub.test_mode:
            if tell:
                # A leak or smoke is real, whatever the alarm is doing.
                urgent = "high" if kind is Kind.HAZARD else "normal"
                self._pretend(title, message, tag, urgent, buttons)
            return
        if tell:
            self._spawn(
                self._push(title, message, tag=tag, level=level, buttons=buttons)
            )
        if kind is Kind.PENDING:
            place = zone.name if self.hub.split else "the alarm"
            self._spawn(self._speak(f"Please disarm {place}."))
        elif kind is Kind.HAZARD:
            self._spawn(self._speak(f"Warning. {message}."))

    # ---- voice -----------------------------------------------------------

    async def _speak(self, message: str) -> None:
        calls = [
            self._call(
                "assist_satellite",
                "announce",
                {"entity_id": satellite, "message": message},
            )
            for satellite in self._usable(c.CONF_SATELLITES)
        ]
        speakers = self._usable(c.CONF_SPEAKERS)
        if speakers and self._o[c.CONF_TTS]:
            calls.append(
                self._call(
                    "tts",
                    "speak",
                    {
                        "entity_id": self._o[c.CONF_TTS],
                        "media_player_entity_id": speakers,
                        "message": message,
                    },
                )
            )
        await asyncio.gather(*calls)

    async def _raise_volume(self) -> None:
        level = self._o[c.CONF_ALARM_VOLUME] / 100
        speakers = self._usable(c.CONF_SPEAKERS)
        before = {}
        for speaker in speakers:
            state = self.hass.states.get(speaker)
            if state and (volume := state.attributes.get("volume_level")) is not None:
                before[speaker] = volume
        await self._remember(before)
        await asyncio.gather(
            *(
                self._call(
                    "media_player",
                    "volume_set",
                    {"entity_id": speaker, "volume_level": level},
                )
                for speaker in speakers
            )
        )

    # ---- putting things back ---------------------------------------------

    async def _remember(self, before: dict[str, Any]) -> None:
        """Save how devices were, before changing them.

        After a restart they still show what the alarm did to them, so what was
        saved first is what counts.
        """
        new = {e: value for e, value in before.items() if e not in self._before}
        if not new:
            return
        self._before |= new
        try:
            async with asyncio.timeout(SAVE_TIMEOUT):
                await self.hub.async_save()
        except Exception as err:  # noqa: BLE001 - a full disk must not stop the alarm
            _LOGGER.error("Could not save how devices were: %r", err)

    @callback
    def _back(self, entity_id: str) -> bool:
        state = self.hass.states.get(entity_id)
        return state is not None and state.state not in (
            STATE_UNAVAILABLE,
            STATE_UNKNOWN,
        )

    async def _put_back(self) -> None:
        """Return devices to how they were. Offline ones follow when they return."""
        ready = {e: v for e, v in self._before.items() if self._back(e)}
        if ready:
            lights = {e: v for e, v in ready.items() if isinstance(v, dict)}
            calls = [
                self._call(
                    "media_player",
                    "volume_set",
                    {"entity_id": entity_id, "volume_level": value},
                )
                for entity_id, value in ready.items()
                if entity_id not in lights
            ]
            if lights:
                calls.append(self._call("scene", "apply", {"entities": lights}))
            await asyncio.gather(*calls)
            self._before = {e: v for e, v in self._before.items() if e not in ready}
            self.hub.async_schedule_save()
        self._wait_for_rest()

    @callback
    def _wait_for_rest(self) -> None:
        self._stop_waiting()
        if self._before:
            self._waiting = async_track_state_change_event(
                self.hass, list(self._before), self._returned
            )

    @callback
    def _stop_waiting(self) -> None:
        if self._waiting:
            self._waiting()
            self._waiting = None

    @callback
    def _returned(self, event: HAEvent[EventStateChangedData]) -> None:
        # During an alarm this waits for its end.
        if self._alarm is None and self._back(event.data["entity_id"]):
            self._stop_waiting()
            self._cleanup = self._spawn(self._after_cleanup(self._cleanup))

    async def _after_cleanup(self, cleanup: asyncio.Task[None] | None) -> None:
        if cleanup and not cleanup.done():
            await asyncio.wait([cleanup])
        await self._put_back()

    @property
    def owes(self) -> bool:
        """Return whether devices still have to be put back."""
        return bool(self._before)

    def dump(self) -> dict[str, Any]:
        """Return how devices were before the alarm changed them."""
        return dict(self._before)

    def load(self, data: dict[str, Any]) -> None:
        """Restore a dump."""
        self._before = dict(data)

    # ---- the alarm itself ------------------------------------------------

    @callback
    def alarm_started(self) -> None:
        """Start the escalating response."""
        if self.hub.test_mode or (self._alarm and not self._alarm.done()):
            return
        self._alarm = self._spawn(self._sound())

    @callback
    def alarm_stopped(self, *, force: bool = False) -> None:
        """Silence everything. `force` also covers a siren left on by a crash."""
        if self._alarm is None and not force:
            return
        if self._alarm:
            self._alarm.cancel()
        if self.hub.test_mode and not self.owes:
            return
        self._cleanup = self._spawn(self._silence(self._alarm))
        self._alarm = None

    async def _sound(self) -> None:
        voice, siren = self._o[c.CONF_VOICE_DELAY], self._o[c.CONF_SIREN_DELAY]
        # A previous alarm may still be restoring lights and volume.
        if self._cleanup and not self._cleanup.done():
            await asyncio.wait([self._cleanup])
        async with asyncio.TaskGroup() as group:
            group.create_task(self._after(voice, self._talk()))
            group.create_task(self._after(voice, self._flash()))
            group.create_task(self._after(siren, self._wail()))

    @staticmethod
    async def _after(delay: float, coro: Coroutine[Any, Any, None]) -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            coro.close()
            raise
        await coro

    async def _talk(self) -> None:
        await self._raise_volume()
        while True:
            await self._speak("Alarm. Alarm. An intruder has been detected.")
            await asyncio.sleep(SPEAK_EVERY)

    async def _flash(self) -> None:
        lights = self._usable(c.CONF_LIGHTS)
        if not lights:
            return
        await self._remember(
            {
                light: {
                    "state": state.state,
                    **{k: v for k, v in state.attributes.items() if k in LIGHT_LOOK},
                }
                for light in lights
                if (state := self.hass.states.get(light)) and self._back(light)
            }
        )
        while True:
            await self._flash_once(lights)

    async def _flash_once(self, lights: list[str]) -> None:
        colour = [x for x in lights if self._has_colour(x)]
        plain = [x for x in lights if x not in colour]
        await asyncio.gather(
            *(
                self._call("light", "turn_on", data)
                for data in (
                    {"entity_id": colour, "brightness": 255, "rgb_color": RED},
                    {"entity_id": plain},
                )
                if data["entity_id"]
            )
        )
        await asyncio.sleep(FLASH_GAP)
        await self._call("light", "turn_off", {"entity_id": lights})
        await asyncio.sleep(FLASH_GAP)

    def _has_colour(self, entity_id: str) -> bool:
        state = self.hass.states.get(entity_id)
        modes = state.attributes.get("supported_color_modes") if state else None
        return bool(set(modes or ()) & {"hs", "rgb", "rgbw", "rgbww", "xy"})

    async def _wail(self) -> None:
        # Repeat: some sirens stop on their own, and one may come back online.
        while True:
            await self._siren(True)
            await asyncio.sleep(SIREN_EVERY)

    async def _siren(self, on: bool) -> None:
        service = "turn_on" if on else "turn_off"
        # Try even unavailable ones when silencing: better a failed call than a
        # siren nobody turned off.
        await asyncio.gather(
            *(
                self._call(
                    entity_id.split(".", 1)[0], service, {"entity_id": entity_id}
                )
                for entity_id in self._o[c.CONF_SIRENS]
            )
        )

    async def _silence(self, alarm: asyncio.Task[None] | None) -> None:
        if alarm:
            await asyncio.wait([alarm])
        await self._siren(False)
        await self._put_back()

    async def async_shutdown(self) -> None:
        """Silence outputs before unloading."""
        self.alarm_stopped()
        if self._cleanup and not self._cleanup.done():
            await asyncio.wait([self._cleanup], timeout=CALL_TIMEOUT)
        self._stop_waiting()

    # ---- privacy ---------------------------------------------------------

    @callback
    def privacy(self, zone: Zone, on: bool) -> None:
        """Blind a zone's indoor cameras while people are in it."""
        if self.hub.test_mode:
            return
        switches = [
            switch
            for switch in self._usable(c.CONF_PRIVACY_SWITCHES)
            if self.hub.zone_id(switch) == zone.id
        ]
        if switches:
            self._spawn(
                self._call(
                    "switch", "turn_on" if on else "turn_off", {"entity_id": switches}
                )
            )
        if self._o[c.CONF_CAMERA_POWER]:
            cameras = [
                camera
                for camera in self._usable(c.CONF_CAMERAS)
                if self.hub.zone_id(camera) == zone.id
                and self.hass.states.get(camera).attributes.get("supported_features", 0)
                & CameraEntityFeature.ON_OFF
            ]
            if cameras:
                self._spawn(
                    self._call(
                        "camera",
                        "turn_off" if on else "turn_on",
                        {"entity_id": cameras},
                    )
                )

    # ---- output test -----------------------------------------------------

    async def async_test(self, output: str) -> None:
        """Briefly run one output for real, even in test mode."""
        if self.hub.sounding:
            # The end of a test would silence the real thing.
            raise ServiceValidationError(
                translation_domain=c.DOMAIN, translation_key="alarm_active"
            )
        if output == "phones":
            await self._push("Kiaʻi", "This is a test alert.", tag="test")
        elif output == "voice":
            await self._speak("This is a test of the alarm system.")
        elif output == "siren":
            try:
                await self._siren(True)
                await asyncio.sleep(2)
            finally:
                await self._siren(False)
        elif output == "lights" and (lights := self._usable(c.CONF_LIGHTS)):
            await self._call(
                "scene",
                "create",
                {"scene_id": TEST_SCENE, "snapshot_entities": lights},
            )
            try:
                for _ in range(TEST_FLASHES):
                    await self._flash_once(lights)
            finally:
                await self._call(
                    "scene", "turn_on", {"entity_id": f"scene.{TEST_SCENE}"}
                )
