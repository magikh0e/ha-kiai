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
    """Refuse codes for a while after repeated wrong ones."""

    def __init__(self) -> None:
        self._failures = 0
        self._until = 0.0

    def locked(self, now: float) -> bool:
        """Return True while codes are refused."""
        return now < self._until

    def failed(self, now: float) -> bool:
        """Record a wrong code. Returns True when this one starts a lockout."""
        self._failures += 1
        if self._failures < MAX_FAILURES:
            return False
        self._failures = 0
        self._until = now + LOCKOUT_SECONDS
        return True

    def succeeded(self) -> None:
        """Forget earlier failures."""
        self._failures = 0
