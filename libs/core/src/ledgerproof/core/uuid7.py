"""UUIDv7 entity ids (CLAUDE.md section 2), RFC 9562 section 5.7.

Layout (128 bits, most significant first)::

    unix_ts_ms:48 | ver=0b0111:4 | rand_a:12 | var=0b10:2 | rand_b:62

``rand_a`` is the section 6.2 "method 1" dedicated counter, so ids from one generator are
strictly increasing even within one millisecond or when the clock steps backwards. A
fresh millisecond seeds the counter with 11 random bits (top bit clear: the rollover
guard). If 4,096 ids are drawn within one millisecond, the timestamp borrows the next
millisecond instead of wrapping. Time and randomness are injected, so ids are
reproducible under a ``FixedClock`` and a seeded ``randbytes``.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Final
from uuid import UUID

from ledgerproof.core.clock import Clock

__all__ = ["UUIDv7Generator", "uuid7_unix_ms"]

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_ONE_MS: Final = timedelta(milliseconds=1)
_VERSION: Final = 0x7
_VARIANT: Final = 0b10
_COUNTER_MAX: Final = 0xFFF
_COUNTER_SEED_MASK: Final = 0x7FF  # rollover guard: a fresh counter keeps its top bit clear
_RAND_B_MASK: Final = (1 << 62) - 1


class UUIDv7Generator:
    """Thread-safe, monotonic UUIDv7 source over an injected clock and byte source."""

    def __init__(self, clock: Clock, randbytes: Callable[[int], bytes] = os.urandom) -> None:
        self._clock = clock
        self._randbytes = randbytes
        self._lock = threading.Lock()
        self._last_ms = -1
        self._counter = 0

    def new(self) -> UUID:
        with self._lock:
            now_ms = _unix_ms(self._clock.now())
            if now_ms > self._last_ms:
                self._last_ms = now_ms
                self._counter = self._random_int(2) & _COUNTER_SEED_MASK
            else:  # same millisecond, or the clock stepped back: stay monotonic
                self._counter += 1
                if self._counter > _COUNTER_MAX:
                    self._last_ms += 1
                    self._counter = self._random_int(2) & _COUNTER_SEED_MASK
            # 48 bits always suffice: datetime.max (year 9999) is ~2.53e14 ms < 2**48.
            rand_b = self._random_int(8) & _RAND_B_MASK
            value = (
                (self._last_ms << 80)
                | (_VERSION << 76)
                | (self._counter << 64)
                | (_VARIANT << 62)
                | rand_b
            )
            return UUID(int=value)

    def _random_int(self, size: int) -> int:
        data = self._randbytes(size)
        if len(data) != size:
            msg = f"randbytes({size}) returned {len(data)} bytes"
            raise ValueError(msg)
        return int.from_bytes(data, "big")


def uuid7_unix_ms(value: UUID) -> int:
    """Return the Unix-epoch millisecond embedded in a UUIDv7."""
    if value.version != _VERSION or (value.int >> 62) & 0b11 != _VARIANT:
        msg = f"not an RFC 9562 version 7 UUID: {value}"
        raise ValueError(msg)
    return value.int >> 80


def _unix_ms(now: datetime) -> int:
    if now.utcoffset() is None:
        msg = "clock returned a naive datetime"
        raise ValueError(msg)
    ms = (now - _EPOCH) // _ONE_MS  # exact integer floor division, no float
    if ms < 0:
        msg = f"UUIDv7 cannot encode instants before 1970-01-01: {now.isoformat()}"
        raise ValueError(msg)
    return ms
