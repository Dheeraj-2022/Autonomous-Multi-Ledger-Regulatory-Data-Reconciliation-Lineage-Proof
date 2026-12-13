"""Injectable time source.

Every timestamp Ledgerproof records (I-3 ``system_time``, I-5 ``created_at``) comes from a
``Clock``. ``SystemClock`` here is the only sanctioned wall-clock read in the codebase:
ruff TID251 bans ``datetime.now()``, ``time.time()`` and friends everywhere else. That
keeps Temporal workflow code (I-4) and tests deterministic by construction.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

__all__ = ["Clock", "FixedClock", "ManualClock", "SystemClock"]


class Clock(Protocol):
    """Anything that can say what instant it is, as an aware UTC datetime."""

    def now(self) -> datetime: ...


def _as_utc(value: datetime, what: str) -> datetime:
    if value.utcoffset() is None:
        msg = f"{what} needs an aware datetime; got a naive one"
        raise ValueError(msg)
    return value.astimezone(UTC)


class SystemClock:
    """The real wall clock, in UTC."""

    def now(self) -> datetime:
        return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class FixedClock:
    """A clock stopped at one instant (normalized to UTC)."""

    at: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "at", _as_utc(self.at, "FixedClock"))

    def now(self) -> datetime:
        return self.at


class ManualClock:
    """A clock moved only by ``advance``; negative deltas simulate an NTP step back."""

    def __init__(self, start: datetime) -> None:
        self._now = _as_utc(start, "ManualClock")
        self._lock = threading.Lock()

    def now(self) -> datetime:
        with self._lock:
            return self._now

    def advance(self, delta: timedelta) -> None:
        given: object = delta  # runtime guard: callers at boundaries may be untyped
        if not isinstance(given, timedelta):
            msg = f"advance() needs a timedelta, got {type(given).__name__}"
            raise TypeError(msg)
        with self._lock:
            self._now += delta
