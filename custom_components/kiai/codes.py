"""PIN storage and the wrong-code lockout.

PINs are stored salted and hashed so they are not readable in backups or
diagnostics at a glance. A short PIN can still be brute-forced by someone who
has the storage file, so this is not a substitute for protecting backups.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Iterable, Mapping
from typing import Any

ITERATIONS = 100_000
MAX_FAILURES = 5
LOCKOUT_SECONDS = 60
MAX_LOCKOUT = 3600
FAILURE_WINDOW = 3600
STRIKE_MEMORY = 86400


def _digest(pin: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac(
        "sha512", pin.encode(), bytes.fromhex(salt), ITERATIONS
    ).hex()


def make_code(name: str, pin: str, zones: Iterable[str] = ()) -> dict[str, Any]:
    """Build a stored record for a new PIN. Blocking: run in the executor.

    Without zones the PIN works everywhere.
    """
    salt = secrets.token_hex(16)
    code: dict[str, Any] = {"name": name, "salt": salt, "hash": _digest(pin, salt)}
    if zones := list(zones):
        code["zones"] = zones
    return code


def match_code(codes: Iterable[Mapping[str, Any]], pin: str) -> str | None:
    """Return whose PIN this is. Blocking: run in the executor."""
    found = None
    for code in codes:
        if hmac.compare_digest(_digest(pin, code["salt"]), code["hash"]):
            found = found or code["name"]
    return found


class Lockout:
    """Refuse codes for a while after repeated wrong ones.

    Each user has their own, so nobody can lock someone else out by guessing.
    A right code does not wipe the slate: a guest with a PIN of their own could
    otherwise keep guessing someone else's. Every further lockout lasts longer.
    """

    def __init__(self) -> None:
        self._failures: dict[str, list[float]] = {}
        self._until: dict[str, float] = {}
        self._strikes: dict[str, int] = {}

    def locked(self, source: str, now: float) -> bool:
        """Return True while this user's codes are refused."""
        return now < self._until.get(source, 0)

    def failed(self, source: str, now: float) -> bool:
        """Record a wrong code. Returns True when this one starts a lockout."""
        if now - self._until.get(source, now) > STRIKE_MEMORY:
            self._strikes.pop(source, None)
        recent = [t for t in self._failures.get(source, ()) if now - t < FAILURE_WINDOW]
        self._failures[source] = [*recent, now]
        if len(recent) + 1 < MAX_FAILURES:
            return False
        strikes = self._strikes.get(source, 0)
        self._strikes[source] = strikes + 1
        self._failures[source] = []
        self._until[source] = now + min(LOCKOUT_SECONDS * 2**strikes, MAX_LOCKOUT)
        return True
