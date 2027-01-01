"""Saved pictures in Home Assistant's Media page."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.media_player import BrowseError, MediaClass
from homeassistant.components.media_source import (
    BrowseMediaSource,
    MediaSource,
    MediaSourceItem,
    PlayMedia,
    Unresolvable,
)
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import DOMAIN, NAME
from .evidence import FILENAME, Evidence, Moment, picture_path, taken

OTHER = "other"
JPEG = "image/jpeg"


async def async_get_media_source(hass: HomeAssistant) -> MediaSource:
    """Return the pictures as a media source."""
    return Pictures(hass)


class Pictures(MediaSource):
    """One folder for each time something happened, newest first."""

    name = NAME

    def __init__(self, hass: HomeAssistant) -> None:
        super().__init__(DOMAIN)
        self.hass = hass

    def _evidence(self) -> Evidence:
        entries = self.hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            raise BrowseError("Kiaʻi is not running")
        return entries[0].runtime_data.evidence

    async def async_resolve_media(self, item: MediaSourceItem) -> PlayMedia:
        """Return where a picture can be fetched."""
        name = item.identifier
        path = picture_path(self.hass, name) if FILENAME.match(name) else None
        if not path or not await self.hass.async_add_executor_job(path.is_file):
            raise Unresolvable("That picture is no longer there")
        return PlayMedia(f"/api/kiai/evidence/{name}", JPEG, path=path)

    async def async_browse_media(self, item: MediaSourceItem) -> BrowseMediaSource:
        """Return the folders, or the pictures in one."""
        evidence = self._evidence()
        other = await evidence.async_unsorted()
        if not item.identifier:
            folders = [
                self._folder(moment["id"], self._title(moment), moment["files"])
                for moment in evidence.moments
            ]
            if other:
                folders.append(self._folder(OTHER, "Other pictures", other))
            return self._folder("", NAME, [], folders)
        if item.identifier == OTHER:
            return self._folder(OTHER, "Other pictures", other, self._pictures(other))
        for moment in evidence.moments:
            if moment["id"] == item.identifier:
                files = moment["files"]
                return self._folder(
                    moment["id"], self._title(moment), files, self._pictures(files)
                )
        raise BrowseError("Those pictures are no longer there")

    @staticmethod
    def _title(moment: Moment) -> str:
        when = dt_util.as_local(datetime.fromisoformat(moment["time"]))
        return f"{when:%b} {when.day}, {_clock(when)} · {moment['message']}"

    @staticmethod
    def _folder(
        identifier: str,
        title: str,
        files: list[str],
        children: list[BrowseMediaSource] | None = None,
    ) -> BrowseMediaSource:
        return BrowseMediaSource(
            domain=DOMAIN,
            identifier=identifier,
            media_class=MediaClass.DIRECTORY,
            media_content_type="",
            title=title,
            can_play=False,
            can_expand=True,
            thumbnail=f"/api/kiai/evidence/{files[0]}" if files else None,
            children=children,
            children_media_class=MediaClass.IMAGE
            if identifier
            else MediaClass.DIRECTORY,
        )

    def _pictures(self, files: list[str]) -> list[BrowseMediaSource]:
        found = []
        for name in files:
            when, camera = taken(name)
            state = self.hass.states.get(camera)
            found.append(
                BrowseMediaSource(
                    domain=DOMAIN,
                    identifier=name,
                    media_class=MediaClass.IMAGE,
                    media_content_type=JPEG,
                    title=f"{_clock(when, True)} {state.name if state else camera}",
                    can_play=True,
                    can_expand=False,
                    thumbnail=f"/api/kiai/evidence/{name}",
                )
            )
        return found


def _clock(when: datetime, seconds: bool = False) -> str:
    return when.strftime("%I:%M:%S %p" if seconds else "%I:%M %p").lstrip("0")
