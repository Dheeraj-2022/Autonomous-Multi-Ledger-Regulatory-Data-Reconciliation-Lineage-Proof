"""Business calendar: weekends, holidays and an explicit coverage window."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerproof.testing.chaos_generator.calendar import (
    BusinessCalendar,
    CalendarRangeError,
    calendar_from_config,
)
from ledgerproof.testing.chaos_generator.config import load_generator_config

ROOT = Path(__file__).resolve().parents[3]
CFG = load_generator_config(ROOT / "config" / "generator" / "default.v1.yaml")
CAL = calendar_from_config(CFG)


def d(text: str) -> date:
    return date.fromisoformat(text)


def test_window_covers_the_fx_lookback_and_the_statement_buffer() -> None:
    assert CAL.first == CFG.start_date - timedelta(days=14)
    assert CAL.last == CFG.start_date + timedelta(days=CFG.days + CFG.statement_buffer_days)
    assert CAL.holidays == frozenset(CFG.holidays)


def test_weekends_and_holidays_are_not_business_days() -> None:
    assert CAL.is_business_day(d("2026-01-02"))  # Friday
    assert not CAL.is_business_day(d("2026-01-03"))  # Saturday
    assert not CAL.is_business_day(d("2026-01-04"))  # Sunday
    assert not CAL.is_business_day(d("2026-01-26"))  # Monday holiday


def test_friday_plus_one_business_day_is_monday() -> None:
    assert CAL.add_business_days(d("2026-01-02"), 1) == d("2026-01-05")


def test_a_monday_holiday_is_skipped() -> None:
    assert CAL.add_business_days(d("2026-01-23"), 1) == d("2026-01-27")


def test_a_friday_holiday_chains_into_the_weekend() -> None:
    assert CAL.add_business_days(d("2026-04-02"), 1) == d("2026-04-06")
    assert CAL.add_business_days(d("2026-04-02"), 2) == d("2026-04-07")


def test_negative_steps_walk_backwards_over_holidays() -> None:
    assert CAL.add_business_days(d("2026-04-06"), -1) == d("2026-04-02")
    assert CAL.add_business_days(d("2026-01-27"), -1) == d("2026-01-23")


def test_a_month_end_holiday_pushes_into_the_next_month() -> None:
    # 2026-03-31 (Tuesday) is a holiday: Monday 03-30 + 1 bd is Wednesday 04-01.
    assert CAL.add_business_days(d("2026-03-30"), 1) == d("2026-04-01")


def test_zero_steps_is_rejected() -> None:
    with pytest.raises(ValueError, match="n must not be 0"):
        CAL.add_business_days(d("2026-01-05"), 0)


def test_next_previous_and_roll_forward() -> None:
    assert CAL.next_business_day(d("2026-01-02")) == d("2026-01-05")
    assert CAL.next_business_day(d("2026-01-03")) == d("2026-01-05")
    assert CAL.previous_business_day(d("2026-01-05")) == d("2026-01-02")
    assert CAL.roll_forward(d("2026-01-05")) == d("2026-01-05")
    assert CAL.roll_forward(d("2026-04-03")) == d("2026-04-06")


def test_business_days_lists_an_inclusive_range() -> None:
    assert CAL.business_days(d("2026-04-01"), d("2026-04-07")) == [
        d("2026-04-01"),
        d("2026-04-02"),
        d("2026-04-06"),
        d("2026-04-07"),
    ]
    assert CAL.business_days(d("2026-04-04"), d("2026-04-05")) == []


def test_dates_outside_the_window_raise() -> None:
    with pytest.raises(CalendarRangeError, match="outside"):
        CAL.is_business_day(CAL.last + timedelta(days=1))
    with pytest.raises(CalendarRangeError, match="outside"):
        CAL.add_business_days(CAL.last, 1)
    with pytest.raises(CalendarRangeError, match="outside"):
        CAL.add_business_days(CAL.first, -1)
    with pytest.raises(CalendarRangeError, match="outside"):
        CAL.business_days(CAL.first - timedelta(days=1), CAL.first)


def test_constructor_rejects_an_inverted_window() -> None:
    with pytest.raises(ValueError, match="first"):
        BusinessCalendar(frozenset(), first=d("2026-02-01"), last=d("2026-01-01"))


_IN_WINDOW = st.dates(min_value=CAL.first, max_value=CAL.last - timedelta(days=60))


@given(start=_IN_WINDOW, n=st.integers(min_value=1, max_value=20))
def test_add_business_days_is_a_business_day_strictly_increasing_and_counts_n(
    start: date, n: int
) -> None:
    result = CAL.add_business_days(start, n)
    assert CAL.is_business_day(result)
    assert result > start
    if n > 1:
        assert result > CAL.add_business_days(start, n - 1)
    between = CAL.business_days(start + timedelta(days=1), result)
    assert len(between) == n


@given(start=_IN_WINDOW, n=st.integers(min_value=1, max_value=8))
def test_backwards_inverts_forwards_from_a_business_day(start: date, n: int) -> None:
    anchor = CAL.roll_forward(start + timedelta(days=20))
    assert CAL.add_business_days(CAL.add_business_days(anchor, n), -n) == anchor
