"""UUIDv7 per RFC 9562 section 5.7 with the section 6.2 method 1 monotonic counter."""

from __future__ import annotations

import random
import threading
import uuid
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerproof.core.clock import FixedClock, ManualClock
from ledgerproof.core.uuid7 import UUIDv7Generator, uuid7_unix_ms

T0 = datetime(2026, 12, 13, 1, 2, 3, 456_789, tzinfo=UTC)
T0_MS = 1_797_123_723_456  # 2026-12-13T01:02:03.456Z, microseconds truncated
COUNTER_SPAN = 4096


def zeros(n: int) -> bytes:
    return bytes(n)


def counter_of(u: uuid.UUID) -> int:
    return (u.int >> 64) & 0xFFF


def test_t0_constant_is_right() -> None:
    assert (T0 - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(milliseconds=1) == T0_MS


def test_version_and_variant_bits() -> None:
    u = UUIDv7Generator(FixedClock(T0)).new()
    assert u.version == 7
    assert u.variant == uuid.RFC_4122
    assert (u.int >> 62) & 0b11 == 0b10
    assert (u.int >> 76) & 0xF == 0x7


def test_timestamp_is_the_clock_millisecond_truncated() -> None:
    assert uuid7_unix_ms(UUIDv7Generator(FixedClock(T0)).new()) == T0_MS


def test_ten_thousand_ids_under_a_frozen_clock_strictly_increase() -> None:
    gen = UUIDv7Generator(FixedClock(T0))
    ids = [gen.new() for _ in range(10_000)]
    assert all(a < b for a, b in pairwise(ids))
    assert len({str(u) for u in ids}) == len(ids)


def test_counter_overflow_borrows_the_next_millisecond() -> None:
    gen = UUIDv7Generator(FixedClock(T0), randbytes=zeros)
    ids = [gen.new() for _ in range(COUNTER_SPAN + 2)]
    assert [counter_of(u) for u in ids[:3]] == [0, 1, 2]
    assert counter_of(ids[COUNTER_SPAN - 1]) == COUNTER_SPAN - 1
    assert uuid7_unix_ms(ids[COUNTER_SPAN - 1]) == T0_MS
    assert uuid7_unix_ms(ids[COUNTER_SPAN]) == T0_MS + 1
    assert counter_of(ids[COUNTER_SPAN]) == 0
    assert ids[COUNTER_SPAN - 1] < ids[COUNTER_SPAN] < ids[COUNTER_SPAN + 1]


def test_fresh_millisecond_counter_starts_in_lower_half() -> None:
    # RFC 9562 section 6.2 rollover guard: the counter's top bit starts clear.
    gen = UUIDv7Generator(ManualClock(T0), randbytes=lambda n: b"\xff" * n)
    u = gen.new()
    assert counter_of(u) == 0x7FF
    assert u.int & ((1 << 62) - 1) == (1 << 62) - 1  # rand_b fully driven by randbytes


def test_clock_moving_backwards_still_increases() -> None:
    clock = ManualClock(T0)
    gen = UUIDv7Generator(clock)
    first = gen.new()
    clock.advance(timedelta(seconds=-5))
    second = gen.new()
    assert second > first
    assert uuid7_unix_ms(second) == T0_MS  # never travels back with the clock
    clock.advance(timedelta(seconds=10))
    third = gen.new()
    assert third > second
    assert uuid7_unix_ms(third) == T0_MS + 5_000


def test_seeded_randbytes_reproduce_ids() -> None:
    def run(seed: int) -> list[uuid.UUID]:
        clock = ManualClock(T0)
        seeded = random.Random(seed)  # noqa: S311 (reproducibility is the point, not secrecy)
        gen = UUIDv7Generator(clock, randbytes=seeded.randbytes)
        out = []
        for _ in range(50):
            out.append(gen.new())
            clock.advance(timedelta(microseconds=700))
        return out

    assert run(7) == run(7)
    assert run(7) != run(8)


def test_ids_are_unique_and_ordered_across_threads() -> None:
    gen = UUIDv7Generator(FixedClock(T0))
    per_thread: list[list[uuid.UUID]] = [[] for _ in range(8)]

    def work(bucket: list[uuid.UUID]) -> None:
        for _ in range(1_500):
            bucket.append(gen.new())

    threads = [threading.Thread(target=work, args=(b,)) for b in per_thread]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    every = [u for bucket in per_thread for u in bucket]
    assert len(set(every)) == len(every) == 12_000
    for bucket in per_thread:
        assert all(a < b for a, b in pairwise(bucket))


def test_rejects_pre_epoch_and_naive_clocks() -> None:
    with pytest.raises(ValueError, match="1970"):
        UUIDv7Generator(FixedClock(datetime(1969, 12, 31, 23, 59, tzinfo=UTC))).new()

    class NaiveClock:
        def now(self) -> datetime:
            return datetime(2026, 1, 1)  # noqa: DTZ001

    with pytest.raises(ValueError, match="naive"):
        UUIDv7Generator(NaiveClock()).new()


def test_rejects_short_randbytes() -> None:
    with pytest.raises(ValueError, match="randbytes"):
        UUIDv7Generator(FixedClock(T0), randbytes=lambda n: b"\x00").new()


@pytest.mark.parametrize("other", [uuid.uuid4(), uuid.UUID(int=0), uuid.NAMESPACE_DNS])
def test_uuid7_unix_ms_rejects_other_versions(other: uuid.UUID) -> None:
    with pytest.raises(ValueError, match="version 7"):
        uuid7_unix_ms(other)


@given(st.lists(st.tuples(st.integers(-3_000, 3_000), st.integers(1, 3)), max_size=40))
def test_any_clock_walk_yields_increasing_ids_never_behind_the_clock(
    walk: list[tuple[int, int]],
) -> None:
    clock = ManualClock(T0)
    gen = UUIDv7Generator(clock)
    previous = gen.new()
    for step_ms, count in walk:
        clock.advance(timedelta(milliseconds=step_ms))
        now_ms = (clock.now() - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(milliseconds=1)
        for _ in range(count):
            current = gen.new()
            assert current > previous
            assert uuid7_unix_ms(current) >= now_ms
            previous = current
