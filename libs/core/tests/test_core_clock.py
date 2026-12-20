"""Clock implementations: always aware UTC; only SystemClock reads the wall clock."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from ledgerproof.core.clock import Clock, FixedClock, ManualClock, SystemClock

IST = timezone(timedelta(hours=5, minutes=30))


def test_all_clocks_satisfy_the_protocol() -> None:
    clocks: list[Clock] = [
        SystemClock(),
        FixedClock(datetime(2026, 1, 1, tzinfo=UTC)),
        ManualClock(datetime(2026, 1, 1, tzinfo=UTC)),
    ]
    for clock in clocks:
        now = clock.now()
        assert now.tzinfo is UTC


def test_system_clock_is_aware_utc_and_current() -> None:
    now = SystemClock().now()
    assert now.tzinfo is UTC
    assert now.year >= 2026


def test_fixed_clock_normalizes_to_utc_and_never_moves() -> None:
    clock = FixedClock(datetime(2026, 1, 1, 5, 30, tzinfo=IST))
    assert clock.now() == clock.now() == datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    assert clock.now().tzinfo is UTC
    assert clock.at.tzinfo is UTC


def test_manual_clock_advances_both_ways() -> None:
    clock = ManualClock(datetime(2026, 1, 1, 5, 30, tzinfo=IST))
    assert clock.now() == datetime(2026, 1, 1, tzinfo=UTC)
    clock.advance(timedelta(milliseconds=1500))
    assert clock.now() == datetime(2026, 1, 1, 0, 0, 1, 500_000, tzinfo=UTC)
    clock.advance(timedelta(seconds=-10))  # an NTP step backwards
    assert clock.now() == datetime(2025, 12, 31, 23, 59, 51, 500_000, tzinfo=UTC)
    assert clock.now().tzinfo is UTC


@pytest.mark.parametrize("make", [FixedClock, ManualClock])
def test_clocks_reject_naive_datetimes(make: type[FixedClock] | type[ManualClock]) -> None:
    with pytest.raises(ValueError, match="naive"):
        make(datetime(2026, 1, 1))  # noqa: DTZ001


def test_manual_clock_rejects_non_timedelta_advance() -> None:
    clock = ManualClock(datetime(2026, 1, 1, tzinfo=UTC))
    with pytest.raises(TypeError, match="timedelta"):
        clock.advance(5)  # type: ignore[arg-type]
