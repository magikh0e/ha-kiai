"""A live view that follows the action from camera to camera."""

from __future__ import annotations

import asyncio
from datetime import datetime
from itertools import cycle
from pathlib import Path
from typing import Any

from aiohttp import web
from homeassistant.components.camera import (
    Camera,
    async_get_image,
    async_get_still_stream,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_CAMERAS, LIVE_VIEW
from .entity import KiaiEntity
from .hub import Hub, KiaiConfigEntry

# Home Assistant gives up on a still after 10 seconds, so answer before that.
TIMEOUT = 8
NO_PICTURE = Path(__file__).parent / "no_picture.jpg"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KiaiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the live view if there are cameras to show."""
    hub = entry.runtime_data
    if hub.options[CONF_CAMERAS]:
        blank = await hass.async_add_executor_job(NO_PICTURE.read_bytes)
        async_add_entities([LiveView(hub, blank)])


class LiveView(KiaiEntity, Camera):
    """Shows the camera nearest the sensor that tripped last."""

    _attr_frame_interval = 1.0
    _switch_check = 0.1  # seconds between looks at whether the camera changed

    def __init__(self, hub: Hub, blank: bytes) -> None:
        Camera.__init__(self)
        KiaiEntity.__init__(self, hub, "live_view", LIVE_VIEW)
        # Browsers hold back the newest frame until a different one arrives.
        # Two versions of the same picture make sure it is really shown.
        self._blank = cycle((blank, blank + b"\0"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return what is on screen and why."""
        since: datetime | None = self.hub.live_since
        return {
            "source": self.hub.live_camera,
            "sensor": self.hub.live_sensor,
            "since": since.isoformat() if since else None,
        }

    async def handle_async_mjpeg_stream(
        self, request: web.Request
    ) -> web.StreamResponse:
        """Stream pictures, without waiting when the view moves to another camera."""
        shown: str | None = None
        hurry = 2

        async def frame() -> bytes | None:
            nonlocal shown, hurry
            waited = 0.0
            while (
                not hurry
                and shown == self.hub.live_camera
                and waited < self._attr_frame_interval
            ):
                await asyncio.sleep(self._switch_check)
                waited += self._switch_check
            if shown != self.hub.live_camera:
                # Browsers show a frame when the next arrives, so send a few quickly.
                shown, hurry = self.hub.live_camera, 2
            elif hurry:
                hurry -= 1
            return await self.async_camera_image()

        return await async_get_still_stream(
            request, frame, "image/jpeg", self._switch_check
        )

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Return a picture from the current camera.

        An old picture would look live, and returning nothing would end the
        stream for good, so a camera that fails gets a clear placeholder.
        """
        if source := self.hub.live_camera:
            try:
                image = await async_get_image(
                    self.hass, source, timeout=TIMEOUT, width=width, height=height
                )
            except Exception:  # noqa: BLE001 - a broken camera gets a placeholder
                pass
            else:
                self.content_type = image.content_type
                return image.content
        self.content_type = "image/jpeg"
        return next(self._blank)
