"""Camera snapshots, stored privately and served through signed links."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, TypedDict

from aiohttp import web
from homeassistant.components.camera import async_get_image
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.components.http.auth import async_sign_path
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CAMERAS,
    CONF_RETENTION_DAYS,
    DOMAIN,
    EVIDENCE_DIR,
    STORAGE_VERSION,
)

_LOGGER = logging.getLogger(__name__)

SHOTS = 3
SHOT_GAP = 2  # seconds
TIMEOUT = 10
MAX_FILES = 1000
LINK_LIFE = timedelta(hours=24)
# Links on the dashboard are replaced long before they end.
SHOWN_LIFE = timedelta(hours=2)
SHOWN_RENEW = 3600
SHOWN = 6
FILENAME = re.compile(r"^\d{8}_\d{6}_\d{6}_[a-z0-9_]{1,200}\.jpg$")


class Moment(TypedDict):
    """What the pictures of one occasion are about."""

    id: str
    time: str
    kind: str
    message: str
    zone: str | None
    files: list[str]


def picture_path(hass: HomeAssistant, name: str) -> Path:
    """Return where a picture is. Check the name against FILENAME first."""
    return Path(hass.config.path(EVIDENCE_DIR)) / name


def taken(name: str) -> tuple[datetime, str]:
    """Return when a picture was taken, and by which camera."""
    day, clock, _, camera = name.removesuffix(".jpg").split("_", 3)
    return datetime.strptime(day + clock, "%Y%m%d%H%M%S"), f"camera.{camera}"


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
        self.moments: list[Moment] = []  # newest first
        self._links: dict[str, tuple[str, float]] = {}
        # Not tied to the entry, and neither is the folder.
        self._store: Store[list[Moment]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.pictures", private=True
        )

    # ---- what the pictures are about -------------------------------------

    async def async_load(self) -> None:
        """Read what the saved pictures are about."""
        try:
            self.moments = await self._store.async_load() or []
        except Exception:
            _LOGGER.exception("Could not read what the saved pictures are about")

    async def async_forget(self) -> None:
        """Delete the descriptions. The pictures are left for the owner."""
        await self._store.async_remove()

    async def async_add(self, moment: Moment) -> None:
        """Save what new pictures are about, with others of the same occasion."""
        for known in self.moments:
            if known["id"] == moment["id"]:
                known["files"] += moment["files"]
                if moment["kind"] == "triggered":
                    known["kind"], known["message"] = moment["kind"], moment["message"]
                break
        else:
            self.moments = sorted(
                [moment, *self.moments], key=lambda m: m["time"], reverse=True
            )
        await self._store.async_save(self.moments)

    async def _async_drop(self, names: set[str]) -> None:
        """Forget pictures that are gone."""
        if not names or not any(names & set(m["files"]) for m in self.moments):
            return
        for moment in self.moments:
            moment["files"] = [f for f in moment["files"] if f not in names]
        self.moments = [m for m in self.moments if m["files"]]
        self._links = {n: link for n, link in self._links.items() if n not in names}
        await self._store.async_save(self.moments)

    async def async_unsorted(self) -> list[str]:
        """Return pictures we know nothing about, newest first."""
        known = {name for moment in self.moments for name in moment["files"]}

        def look() -> list[str]:
            if not self.path.is_dir():
                return []
            found = {f.name for f in self.path.iterdir() if FILENAME.match(f.name)}
            return sorted(found - known, reverse=True)

        return await self.hass.async_add_executor_job(look)

    def latest(self) -> list[dict[str, Any]]:
        """Return the newest occasions, each with a link to its first picture."""
        return [
            {
                "id": moment["id"],
                "time": moment["time"],
                "kind": moment["kind"],
                "message": moment["message"],
                "zone": moment["zone"],
                "count": len(moment["files"]),
                "image": self._shown(moment["files"][0]),
            }
            for moment in self.moments[:SHOWN]
        ]

    def _shown(self, name: str) -> str:
        # A new link every time would make the dashboard reload the picture.
        link, made = self._links.get(name, ("", 0.0))
        now = dt_util.utcnow().timestamp()
        if not link or abs(now - made) >= SHOWN_RENEW:
            link = self.link(name, SHOWN_LIFE)
            self._links[name] = (link, now)
        return link

    # ---- taking them -----------------------------------------------------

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
        await self.async_cleanup()
        return files

    async def _shoot(self, camera: str) -> str | None:
        try:
            image = await async_get_image(self.hass, camera, timeout=TIMEOUT)
            stamp = dt_util.now().strftime("%Y%m%d_%H%M%S_%f")
            name = f"{stamp}_{camera.split('.', 1)[1]}.jpg"
            await self.hass.async_add_executor_job(self._write, name, image.content)
        except Exception as err:  # noqa: BLE001 - other cameras must carry on
            _LOGGER.warning("No snapshot from %s: %r", camera, err)
            return None
        return name

    def _write(self, name: str, content: bytes) -> None:
        self.path.mkdir(mode=0o700, exist_ok=True)
        (self.path / name).write_bytes(content)

    def link(self, name: str, life: timedelta = LINK_LIFE) -> str:
        """Return a temporary link a phone can open without logging in."""
        return async_sign_path(
            self.hass,
            f"/api/kiai/evidence/{name}",
            life,
            use_content_user=True,
        )

    async def async_delete(self, names: Iterable[str]) -> None:
        """Delete named snapshots."""
        names = set(names)

        def delete() -> None:
            for name in names:
                if FILENAME.match(name):
                    (self.path / name).unlink(missing_ok=True)

        await self.hass.async_add_executor_job(delete)
        await self._async_drop(names)

    async def async_cleanup(self, _: datetime | None = None) -> None:
        """Delete snapshots past their keep time, and the oldest over the cap."""
        cutoff = (dt_util.now() - timedelta(days=self._days)).strftime("%Y%m%d_%H%M%S")

        known = {name for moment in self.moments for name in moment["files"]}

        def clean() -> set[str]:
            """Return the pictures we knew that are gone."""
            if not self.path.is_dir():
                return known
            # Names start with a timestamp, so they sort by age. Anything that
            # does not look like ours is left alone.
            names = sorted(
                f.name for f in self.path.iterdir() if FILENAME.match(f.name)
            )
            extra = max(0, len(names) - MAX_FILES)
            for index, name in enumerate(names):
                if index < extra or name < cutoff:
                    (self.path / name).unlink(missing_ok=True)
            return {name for name in known if not (self.path / name).is_file()}

        await self._async_drop(await self.hass.async_add_executor_job(clean))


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
        path = picture_path(hass, name)
        if not await hass.async_add_executor_job(path.is_file):
            raise web.HTTPNotFound
        return web.FileResponse(path, headers={"Cache-Control": "private, no-store"})
