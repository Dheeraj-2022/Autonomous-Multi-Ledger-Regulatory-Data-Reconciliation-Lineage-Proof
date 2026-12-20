"""Business-day calendar with an explicit coverage window.

Weekends (Saturday, Sunday) and configured holidays are not business days. The holiday
list is only known inside ``[first, last]``, so any lookup outside it raises
``CalendarRangeError`` instead of silently treating unknown dates as business days.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final

from ledgerproof.testing.chaos_generator.config import GeneratorConfig

_ONE_DAY: Final = timedelta(days=1)
_SATURDAY: Final = 5
#: Calendar days before ``start_date`` covered, for FX look-backs (value date - k bd).
LOOKBACK_DAYS: Final = 14


class CalendarRangeError(ValueError):
    """A date outside the calendar's coverage window was used."""


@dataclass(frozen=True, slots=True)
class BusinessCalendar:
    holidays: frozenset[date]
    first: date
    last: date

    def __init__(self, holidays: frozenset[date], *, first: date, last: date) -> None:
        if first > last:
            msg = f"first {first} is after last {last}"
            raise ValueError(msg)
        object.__setattr__(self, "holidays", frozenset(holidays))
        object.__setattr__(self, "first", first)
        object.__setattr__(self, "last", last)

    def _check(self, d: date) -> None:
        if not self.first <= d <= self.last:
            msg = f"{d} is outside the calendar window {self.first}..{self.last}"
            raise CalendarRangeError(msg)

    def is_business_day(self, d: date) -> bool:
        self._check(d)
        return d.weekday() < _SATURDAY and d not in self.holidays

    def add_business_days(self, d: date, n: int) -> date:
        """The n-th business day strictly after ``d`` (n > 0) or strictly before (n < 0)."""
        if n == 0:
            msg = "n must not be 0 (use roll_forward for 'this or the next business day')"
            raise ValueError(msg)
        step = _ONE_DAY if n > 0 else -_ONE_DAY
        remaining = abs(n)
        current = d
        while remaining:
            current += step
            if self.is_business_day(current):
                remaining -= 1
        return current

    def next_business_day(self, d: date) -> date:
        return self.add_business_days(d, 1)

    def previous_business_day(self, d: date) -> date:
        return self.add_business_days(d, -1)

    def roll_forward(self, d: date) -> date:
        """``d`` if it is a business day, else the next one."""
        return d if self.is_business_day(d) else self.next_business_day(d)

    def business_days(self, start: date, end: date) -> list[date]:
        """Business days in ``[start, end]``, in order."""
        self._check(start)
        self._check(end)
        days = (start + timedelta(days=i) for i in range((end - start).days + 1))
        return [day for day in days if self.is_business_day(day)]


def calendar_from_config(cfg: GeneratorConfig) -> BusinessCalendar:
    """Window: ``LOOKBACK_DAYS`` before the period to the end of the statement buffer."""
    return BusinessCalendar(
        frozenset(cfg.holidays),
        first=cfg.start_date - timedelta(days=LOOKBACK_DAYS),
        last=cfg.start_date + timedelta(days=cfg.days + cfg.statement_buffer_days),
    )
