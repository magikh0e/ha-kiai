"""Notices that Kiaʻi was off, and says so once it can."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from yarl import URL

from .const import DOMAIN, STORAGE_VERSION
from .engine import SHELL, State, Status

if TYPE_CHECKING:
    from .hub import Hub

_LOGGER = logging.getLogger(__name__)

BEAT = 60  # seconds between signs of life
# After a start: time for sensors to report and for the clock to be set. Some
# small computers wake up believing it is still the moment they lost power.
SETTLE = 60
ORDINARY = 300  # a proper restart or update that takes less is not worth a word
RETRY = 60
MAX_TRIES = 10
MAX_REPORTS = 5
CONNECT_TIMEOUT = 5


def clock(when: float) -> str:
    """Return a time people can read, with the date unless it is today."""
    local = dt_util.as_local(dt_util.utc_from_timestamp(when))
    text = local.strftime("%I:%M %p").lstrip("0")
    if local.date() == dt_util.now().date():
        return text
    return f"{local:%b} {local.day}, {text}"


def span(seconds: float) -> str:
    """Return a length of time people can read."""
    minutes = max(1, round(seconds / 60))
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours} h {minutes} min" if minutes else f"{hours} h"
    days, hours = divmod(hours, 24)
    return f"{days} d {hours} h" if hours else f"{days} d"


class Outage:
    """Leaves a sign of life every minute, and compares it after a start."""

    def __init__(self, hass: HomeAssistant, hub: Hub) -> None:
        self.hass = hass
        self.hub = hub
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{hub.entry.entry_id}.alive", private=True
        )
        self._started = 0.0
        self._stopped = False
        self._tries = 0
        # The silence before this start, until we know how long it was.
        self._gap: dict[str, Any] | None = None
        # Outages no phone has been told about yet.
        self._reports: list[dict[str, Any]] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self._timer: CALLBACK_TYPE | None = None

    async def async_start(self) -> None:
        """Read the last sign of life and start leaving new ones."""
        self._started = time.monotonic()
        try:
            stored = await self._store.async_load() or {}
            self._reports = list(stored.get("reports", []))
            # Lost power again before we could tell: it is one long outage.
            self._gap = stored.get("gap")
            if self._gap is None and "time" in stored:
                self._gap = {key: stored[key] for key in ("time", "clean", "open")}
        except Exception:
            _LOGGER.exception("Could not read when the alarm was last running")
        self._unsubs = [
            async_track_time_interval(self.hass, self._beat, timedelta(seconds=BEAT)),
            self.hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, self._stopping),
            async_at_started(self.hass, self._settle),
        ]
        await self._save()

    async def async_stop(self) -> None:
        """Leave word that this is a proper stop."""
        if self._stopped:
            return
        self._stopped = True
        for unsub in self._unsubs:
            unsub()
        self._unsubs = []
        self._cancel()
        await self._save(clean=True)

    async def async_forget(self) -> None:
        """Delete what was saved."""
        await self._store.async_remove()

    async def _stopping(self, _: Event) -> None:
        await self.async_stop()

    async def _beat(self, _: datetime) -> None:
        if not self._stopped:
            await self._save()

    async def _save(self, *, clean: bool = False) -> None:
        if self._stopped and not clean:
            return  # a proper stop has the last word
        try:
            await self._store.async_save(
                {
                    "time": self.hub.now(),
                    "clean": clean,
                    "open": self._open(),
                    "gap": self._gap,
                    "reports": self._reports,
                }
            )
        except Exception as err:  # noqa: BLE001 - a full disk must not stop the alarm
            _LOGGER.error("Could not save a sign of life: %r", err)

    def _open(self) -> list[str]:
        return [
            entity_id
            for zone in self.hub.zones
            for entity_id, sensor in zone.engine.sensors.items()
            if sensor.role in SHELL and zone.engine.status[entity_id] is Status.OPEN
        ]

    # ---- after a start ---------------------------------------------------

    @callback
    def _cancel(self) -> None:
        if self._timer:
            self._timer()
            self._timer = None

    @callback
    def _settle(self, _: HomeAssistant) -> None:
        if self._gap or self._reports:
            self._timer = async_call_later(self.hass, SETTLE, self._judge)

    async def _judge(self, _: datetime) -> None:
        """Decide whether the silence before this start was an outage."""
        self._timer = None
        gap, self._gap = self._gap, None
        if gap:
            back = self.hub.now() - (time.monotonic() - self._started)
            away = back - gap["time"]
            if away >= (ORDINARY if gap["clean"] else 0):
                report = {**gap, "back": back}
                self._reports = [*self._reports, report][-MAX_REPORTS:]
                text = self._when(report)
                self.hub.note("outage", text)
                self.hub.responder.outage_noted(f"{text} {self._now()}")
            await self._save()
        if self._reports:
            await self._tell()

    async def _tell(self, _: datetime | None = None) -> None:
        """Tell the phones, once there is a way to reach them.

        The router often takes longer to come back than Home Assistant, and
        nothing says so when an alert did not get out.
        """
        self._timer = None
        sent = await self._online() and await self.hub.responder.outage(
            f"{' '.join(self._when(report) for report in self._reports)} {self._now()}",
            # Something to look at, not just something to know.
            urgent=not self.hub.disarmed or bool(self._changed()),
        )
        if self._stopped:
            return
        if sent is None:
            self._tries += 1
        if sent or self._tries >= MAX_TRIES:
            self._reports = []
            await self._save()
            return
        self._timer = async_call_later(self.hass, RETRY, self._tell)

    async def _online(self) -> bool:
        """Return whether the service that alerts the phones can be reached."""
        servers = {
            (url.host, url.port)
            for entry in self.hass.config_entries.async_entries("mobile_app")
            if (push := (entry.data.get("app_data") or {}).get("push_url"))
            and (url := URL(push)).host
        }
        if not servers:
            return True
        return any(await asyncio.gather(*(self._reach(*x) for x in servers)))

    @staticmethod
    async def _reach(host: str, port: int) -> bool:
        try:
            async with asyncio.timeout(CONNECT_TIMEOUT):
                _, writer = await asyncio.open_connection(host, port)
        except OSError:  # includes TimeoutError
            return False
        writer.close()
        return True

    # ---- wording ---------------------------------------------------------

    @staticmethod
    def _when(report: dict[str, Any]) -> str:
        start, back = report["time"], report["back"]
        why = (
            "Home Assistant was shut down."
            if report["clean"]
            else "It looks like a power cut or a crash."
        )
        if clock(start) == clock(back):
            return f"Kiaʻi was off for a moment at {clock(back)}. {why}"
        return (
            f"Kiaʻi was off from {clock(start)} to {clock(back)} "
            f"({span(back - start)}). {why}"
        )

    def _changed(self) -> set[str]:
        """Return what is open now and was closed before the first outage."""
        before = self._reports[0]["open"] if self._reports else []
        return set(self._open()) - set(before)

    def _now(self) -> str:
        """Return how things are at this moment."""
        hub, changed = self.hub, self._changed()
        armed = [z for z in hub.zones if z.engine.state is not State.DISARMED]
        if hub.sounding:
            text = "The alarm is going off."
        elif not armed:
            text = "The alarm is disarmed."
        elif not hub.split:
            text = f"The alarm is armed ({hub.main.engine.mode})."
        else:
            text = f"Armed: {', '.join(zone.name for zone in armed)}."
            if off := [zone.name for zone in hub.zones if zone not in armed]:
                text += f" Disarmed: {', '.join(off)}."
        if changed:
            text += f" Open now, closed before: {hub.names(sorted(changed))}."
        if still := [e for e in self._open() if e not in changed]:
            text += f" Still open: {hub.names(still)}."
        return text
