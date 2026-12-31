"""A live view that follows the action from camera to camera."""

from __future__ import annotations

from datetime import datetime
from itertools import cycle
from pathlib import Path
from typing import Any

from homeassistant.components.camera import Camera, async_get_image
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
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
            except HomeAssistantError:
                pass
            else:
                self.content_type = image.content_type
                return image.content
        self.content_type = "image/jpeg"
        return next(self._blank)
