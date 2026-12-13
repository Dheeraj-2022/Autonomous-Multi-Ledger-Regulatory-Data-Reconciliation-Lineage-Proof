"""One CSV file per calendar month, opened (with its header) on the month's first day."""

from __future__ import annotations

import csv
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from types import TracebackType
from typing import Protocol, Self, TextIO


class CsvWriter(Protocol):
    def writerow(self, row: Sequence[str], /) -> object: ...


class MonthlyCsv:
    """Days must arrive in order; every month that sees a day gets a file, even if empty."""

    def __init__(
        self, directory: Path, name: Callable[[date], str], columns: Sequence[str]
    ) -> None:
        self._directory = directory
        self._name = name
        self._columns = list(columns)
        self._month: tuple[int, int] | None = None
        self._handle: TextIO | None = None
        self._writer: CsvWriter | None = None
        self._last_day: date | None = None

    def writer(self, day: date) -> CsvWriter:
        """The CSV writer for ``day``'s month (a new file when the month changes)."""
        if self._last_day is not None and day <= self._last_day:
            msg = f"days must increase: {day} after {self._last_day}"
            raise ValueError(msg)
        self._last_day = day
        if self._writer is None or self._month != (day.year, day.month):
            self.close()
            self._month = (day.year, day.month)
            path = self._directory / self._name(day)
            self._handle = path.open("x", encoding="utf-8", newline="")
            self._writer = csv.writer(self._handle, lineterminator="\n")
            self._writer.writerow(self._columns)
        return self._writer

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
        self._handle = None
        self._writer = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()
