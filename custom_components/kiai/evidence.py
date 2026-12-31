"""Camera snapshots, stored privately and served through signed links."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from aiohttp import web
from homeassistant.components.camera import async_get_image
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.components.http.auth import async_sign_path
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import CONF_CAMERAS, CONF_RETENTION_DAYS, DOMAIN, EVIDENCE_DIR

_LOGGER = logging.getLogger(__name__)

SHOTS = 3
SHOT_GAP = 2  # seconds
TIMEOUT = 10
MAX_FILES = 1000
LINK_LIFE = timedelta(hours=24)
FILENAME = re.compile(r"^\d{8}_\d{6}_\d{6}_[a-z0-9_]{1,200}\.jpg$")


def area_of(hass: HomeAssistant, entity_id: str) -> str | None:
    entity = er.async_get(hass).async_get(entity_id)
    if entity is None:
        return None
    if entity.area_id:
        return entity.area_id
    device = dr.async_get(hass).async_get(entity.device_id or "")
    return device.area_id if device else None


class Evidence:
    """Takes, stores and expires snapshots."""

    def __init__(self, hass: HomeAssistant, options: Mapping[str, Any]) -> None:
        self.hass = hass
        self.path = Path(hass.config.path(EVIDENCE_DIR))
        self._cameras: list[str] = options[CONF_CAMERAS]
        self._days: int = options[CONF_RETENTION_DAYS]

    def cameras_for(self, entity_id: str | None) -> list[str]:
        """Return usable cameras, those in the sensor's area first."""
        registry = er.async_get(self.hass)
        usable = [
            camera
            for camera in self._cameras
            if (state := self.hass.states.get(camera))
            and state.state != STATE_UNAVAILABLE
            # Our own live view shows these cameras; it must not show itself.
            and not (
                (entity := registry.async_get(camera)) and entity.platform == DOMAIN
            )
        ]
        area = area_of(self.hass, entity_id) if entity_id else None
        return sorted(
            usable, key=lambda cam: area is None or area_of(self.hass, cam) != area
        )

    def camera_near(self, entity_id: str) -> str | None:
        """Return a usable camera in the sensor's own area, if there is one."""
        area = area_of(self.hass, entity_id)
        cameras = self.cameras_for(entity_id)
        if area and cameras and area_of(self.hass, cameras[0]) == area:
            return cameras[0]
        return None

    async def async_capture(self, entity_id: str | None) -> list[str]:
        """Take a short burst on every camera. Returns saved file names."""
        cameras = self.cameras_for(entity_id)
        if not cameras:
            return []
        files: list[str] = []
        for shot in range(SHOTS):
            if shot:
                await asyncio.sleep(SHOT_GAP)
            results = await asyncio.gather(*(self._shoot(cam) for cam in cameras))
            files += [name for name in results if name]
        return files

    async def _shoot(self, camera: str) -> str | None:
        try:
            image = await async_get_image(self.hass, camera, timeout=TIMEOUT)
            stamp = dt_util.now().strftime("%Y%m%d_%H%M%S_%f")
            name = f"{stamp}_{camera.split('.', 1)[1]}.jpg"
            await self.hass.async_add_executor_job(self._write, name, image.content)
        except (HomeAssistantError, OSError, TimeoutError) as err:
            _LOGGER.warning("No snapshot from %s: %s", camera, err)
            return None
        return name

    def _write(self, name: str, content: bytes) -> None:
        self.path.mkdir(mode=0o700, exist_ok=True)
        (self.path / name).write_bytes(content)

    def link(self, name: str) -> str:
        """Return a temporary link a phone can open without logging in."""
        return async_sign_path(
            self.hass,
            f"/api/kiai/evidence/{name}",
            LINK_LIFE,
            use_content_user=True,
        )

    async def async_delete(self, names: Iterable[str]) -> None:
        """Delete named snapshots."""

        def delete() -> None:
            for name in names:
                if FILENAME.match(name):
                    (self.path / name).unlink(missing_ok=True)

        await self.hass.async_add_executor_job(delete)

    async def async_cleanup(self, _: datetime | None = None) -> None:
        """Delete snapshots past their keep time, and the oldest over the cap."""
        cutoff = (dt_util.now() - timedelta(days=self._days)).strftime("%Y%m%d_%H%M%S")

        def clean() -> None:
            if not self.path.is_dir():
                return
            # Names start with a timestamp, so they sort by age. Anything that
            # does not look like ours is left alone.
            names = sorted(
                f.name for f in self.path.iterdir() if FILENAME.match(f.name)
            )
            extra = max(0, len(names) - MAX_FILES)
            for index, name in enumerate(names):
                if index < extra or name < cutoff:
                    (self.path / name).unlink(missing_ok=True)

        await self.hass.async_add_executor_job(clean)


class EvidenceView(HomeAssistantView):
    """Serves snapshots to logged-in users and signed links only."""

    url = "/api/kiai/evidence/{name}"
    name = "api:kiai:evidence"
    requires_auth = True

    async def get(self, request: web.Request, name: str) -> web.StreamResponse:
        """Return one snapshot."""
        hass = request.app[KEY_HASS]
        if not FILENAME.match(name):
            raise web.HTTPNotFound
        path = Path(hass.config.path(EVIDENCE_DIR)) / name
        if not await hass.async_add_executor_job(path.is_file):
            raise web.HTTPNotFound
        return web.FileResponse(path, headers={"Cache-Control": "private, no-store"})
