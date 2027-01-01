"""Buttons on phone alerts.

A tap comes back as an event that any signed-in app could send. So every button
carries a random key that only the alert itself contains, and a tap only counts
when it comes from a user who may control the alarm.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .engine import Mode

if TYPE_CHECKING:
    from .hub import Hub, Zone

_LOGGER = logging.getLogger(__name__)

EVENT = "mobile_app_notification_action"
PREFIX = "KIAI_"
LIFETIME = 3600  # seconds


class Press(StrEnum):
    """What a button does."""

    SILENCE = "silence"
    PANIC = "panic"
    ARM = "arm"


@dataclass(frozen=True, slots=True)
class Button:
    """What to do when a key comes back."""

    press: Press
    # Each zone it is about, and the mode to arm it in.
    targets: tuple[tuple[str, Mode | None], ...]
    # Open or offline sensors the alert named. Arming skips these and no others.
    accepted: tuple[str, ...] = ()


class PhoneButtons:
    """Hands out buttons and acts on them."""

    def __init__(self, hass: HomeAssistant, hub: Hub) -> None:
        self.hass = hass
        self.hub = hub
        self._live: dict[str, tuple[Button, float]] = {}

    @callback
    def async_listen(self) -> CALLBACK_TYPE:
        """Wait for taps."""
        return self.hass.bus.async_listen(EVENT, self._tapped)

    # ---- handing out -----------------------------------------------------

    @callback
    def _offer(self, button: Button, title: str, **extra: Any) -> dict[str, Any]:
        now = self.hub.now()
        self._live = {k: v for k, v in self._live.items() if v[1] > now}
        # The picture that follows an alert replaces it, buttons included.
        key = next((k for k, v in self._live.items() if v[0] == button), None)
        key = key or secrets.token_hex(16)
        self._live[key] = (button, now + LIFETIME)
        return {"action": f"{PREFIX}{key}", "title": title, **extra}

    @callback
    def silence(self, zone: Zone) -> dict[str, Any]:
        """Return a button that stops the noise. Needs an unlocked phone."""
        button = Button(Press.SILENCE, ((zone.id, None),))
        return self._offer(button, "Silence", authenticationRequired=True)

    @callback
    def panic(self, zone: Zone) -> dict[str, Any]:
        """Return a button that sounds the alarm."""
        button = Button(Press.PANIC, ((zone.id, None),))
        return self._offer(button, "Panic", destructive=True)

    @callback
    def arm(
        self,
        targets: Iterable[tuple[Zone, Mode]],
        title: str,
        accepted: Iterable[str] = (),
    ) -> dict[str, Any]:
        """Return a button that arms zones."""
        button = Button(
            Press.ARM,
            tuple((zone.id, mode) for zone, mode in targets),
            tuple(sorted(accepted)),
        )
        return self._offer(button, title)

    @callback
    def end_silence(self, zone: Zone) -> None:
        """Take back Silence, so it cannot quiet a later alarm."""
        self._live = {
            k: v
            for k, v in self._live.items()
            if v[0].press is not Press.SILENCE or v[0].targets[0][0] != zone.id
        }

    # ---- taps ------------------------------------------------------------

    async def _tapped(self, event: Event) -> None:
        action = event.data.get("action")
        if not isinstance(action, str) or not action.startswith(PREFIX):
            return
        user_id = event.context.user_id
        user = await self.hass.auth.async_get_user(user_id) if user_id else None
        if user is None or not user.is_active:
            return
        button, expires = self._live.get(action.removeprefix(PREFIX), (None, 0.0))
        zones = {zone.id: zone for zone in self.hub.zones}
        if (
            button is None
            or expires <= self.hub.now()
            or any(zone_id not in zones for zone_id, _ in button.targets)
        ):
            # Someone who expects an alarm to be on must hear that it is not.
            if user.permissions.check_entity(
                self._panel(self.hub.main), POLICY_CONTROL
            ):
                self.hub.responder.notice(
                    "Button not used", "That alert is too old. Open Kiaʻi instead."
                )
            return
        targets = [(zones[zone_id], mode) for zone_id, mode in button.targets]
        if not all(
            user.permissions.check_entity(self._panel(zone), POLICY_CONTROL)
            for zone, _ in targets
        ):
            _LOGGER.warning("%s may not control the alarm", user.name)
            return
        zone = targets[0][0]
        if button.press is Press.SILENCE:
            self.hub.async_silence(zone, user.name)
        elif button.press is Press.PANIC:
            self.hub.async_panic(user.name, zone)
        else:
            try:
                self.hub.async_arm_targets(targets, button.accepted, user.name)
            except ServiceValidationError as err:
                self.hub.responder.notice("Not armed", str(err), level="high")

    def _panel(self, zone: Zone) -> str:
        key = "panel" if zone.is_main else f"zone_{zone.id}"
        found = er.async_get(self.hass).async_get_entity_id(
            "alarm_control_panel", DOMAIN, f"{self.hub.entry.entry_id}_{key}"
        )
        return found or "alarm_control_panel.kiai"

    # ---- persistence -----------------------------------------------------

    def dump(self) -> dict[str, Any]:
        """Return the live buttons, so they still work after a restart."""
        return {
            key: {**asdict(button), "expires": expires}
            for key, (button, expires) in self._live.items()
        }

    def load(self, data: Mapping[str, Any]) -> None:
        """Restore a dump."""
        self._live = {
            key: (
                Button(
                    Press(item["press"]),
                    tuple((z, Mode(m) if m else None) for z, m in item["targets"]),
                    tuple(item["accepted"]),
                ),
                item["expires"],
            )
            for key, item in data.items()
        }
