"""File and field formats of ledger-files.v1 (contract section 1): text, CSV, scalars."""

from __future__ import annotations

import codecs
import csv
import io
import re
from collections.abc import Collection, Iterator
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Final

from ledgerproof.core.currency import get_currency
from ledgerproof.testing.oracle.records import (
    FOREIGN_CURRENCIES,
    HOME_CURRENCY,
    ContractViolationError,
)

__all__ = [
    "BANK_A_REF",
    "BANK_B_REF",
    "BATCH_ID",
    "CURRENCIES",
    "JOURNAL_ID",
    "MERCHANT_ID",
    "ORDER_ID",
    "PAYMENT_METHODS",
    "TXN_ID",
    "Ascending",
    "Fields",
    "expect_names",
    "names_in",
    "read_csv",
    "read_text",
]

CURRENCIES: Final = frozenset({HOME_CURRENCY, *FOREIGN_CURRENCIES})
PAYMENT_METHODS: Final = frozenset({"CARD", "NETBANKING", "WALLET"})

TXN_ID: Final = re.compile(r"GTX[0-9]{10}")
ORDER_ID: Final = re.compile(r"ORD[0-9]{10}")
MERCHANT_ID: Final = re.compile(r"MID[0-9]{4}")
BATCH_ID: Final = re.compile(r"SB[0-9]{8}")
JOURNAL_ID: Final = re.compile(r"JE[0-9]{10}")
BANK_A_REF: Final = re.compile(r"BRA[0-9]{11}")
BANK_B_REF: Final = re.compile(r"BRB[0-9]{11}")

# 28 integer digits: what NUMERIC(38,10) holds (CLAUDE.md section 2).
_AMOUNT: Final = {
    code: re.compile(rf"-?[0-9]{{1,28}}\.[0-9]{{{get_currency(code).minor_units}}}")
    for code in CURRENCIES
}
_INTEGER: Final = re.compile(r"-?[0-9]{1,9}")
_DAY: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
# A whole, well-formed quoted field: opened after a separator and closed before one.
_QUOTED_FIELD: Final = re.compile(r'(?<![^,\r\n])"[^"]*(?:""[^"]*)*"(?![^,\r\n])')


@lru_cache(maxsize=4096)
def _parse_day(text: str) -> date | None:
    if _DAY.fullmatch(text) is None:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def names_in(root: Path, directory: str) -> set[str]:
    try:
        return {entry.name for entry in (root / directory).iterdir()}
    except OSError as exc:
        raise ContractViolationError(directory, "directory", "is missing") from exc


def expect_names(root: Path, directory: str, expected: Collection[str]) -> None:
    """The directory must hold exactly ``expected``: nothing is missing or ignored."""
    found = names_in(root, directory)
    for name in sorted(set(expected) - found):
        raise ContractViolationError(f"{directory}/{name}", "file", "is missing")
    for name in sorted(found - set(expected)):
        raise ContractViolationError(
            f"{directory}/{name}", "file", "is not a file this dataset's windows call for"
        )


def read_text(root: Path, file: str) -> str:
    try:
        data = (root / file).read_bytes()
    except OSError as exc:
        raise ContractViolationError(file, "file", "is missing or unreadable") from exc
    if data.startswith(codecs.BOM_UTF8):
        raise ContractViolationError(file, "file", "starts with a byte-order mark")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ContractViolationError(file, f"byte {exc.start}", "is not UTF-8") from exc


class Fields:
    """One CSV record; every accessor checks the format the contract gives the column."""

    __slots__ = ("_file", "_number", "_values")

    def __init__(self, file: str, number: int, values: dict[str, str]) -> None:
        self._file = file
        self._number = number
        self._values = values

    def violation(self, rule: str) -> ContractViolationError:
        first = next(iter(self._values.values()))
        return ContractViolationError(self._file, f"record {self._number} ({first!r})", rule)

    def require(self, condition: bool, rule: str) -> None:
        if not condition:
            raise self.violation(rule)

    def _malformed(self, column: str, shape: str) -> ContractViolationError:
        return self.violation(f"{column} {self._values[column]!r} is not {shape}")

    def is_empty(self, column: str) -> bool:
        return not self._values[column]

    def text(self, column: str) -> str:
        value = self._values[column]
        if not value:
            raise self._malformed(column, "a value")
        return value

    def id(self, column: str, pattern: re.Pattern[str]) -> str:
        value = self._values[column]
        if pattern.fullmatch(value) is None:
            raise self._malformed(column, f"an id of the form {pattern.pattern}")
        return value

    def one_of(self, column: str, choices: Collection[str]) -> str:
        value = self._values[column]
        if value not in choices:
            raise self._malformed(column, f"one of {', '.join(sorted(choices))}")
        return value

    def integer(self, column: str) -> int:
        value = self._values[column]
        if _INTEGER.fullmatch(value) is None:
            raise self._malformed(column, "an integer")
        return int(value)

    def amount(self, column: str, currency: str) -> Decimal:
        value = self._values[column]
        if _AMOUNT[currency].fullmatch(value) is None:
            raise self._malformed(column, f"a {currency} amount")
        return Decimal(value)

    def rate(self, column: str, pattern: re.Pattern[str]) -> Decimal:
        value = self._values[column]
        if pattern.fullmatch(value) is None:
            raise self._malformed(column, f"a rate of the form {pattern.pattern}")
        return Decimal(value)

    def day(self, column: str) -> date:
        parsed = _parse_day(self._values[column])
        if parsed is None:
            raise self._malformed(column, "a YYYY-MM-DD date")
        return parsed


class Ascending:
    """Guards a file's stated record order, which also makes its sort key unique."""

    def __init__(self) -> None:
        self._last: tuple[str, ...] = ()

    def follow(self, record: Fields, key: tuple[str, ...]) -> None:
        if key == self._last:
            raise record.violation(f"repeats the key {', '.join(key)}")
        if key < self._last:
            raise record.violation("is out of the file's stated order")
        self._last = key


def read_csv(root: Path, file: str, columns: tuple[str, ...]) -> Iterator[Fields]:
    """Yield the records of one CSV file after checking its line endings and header."""
    text = read_text(root, file)
    outside_quotes = _QUOTED_FIELD.sub("", text) if '"' in text else text
    if '"' in outside_quotes:
        raise ContractViolationError(file, "file", "has a misplaced or unclosed quote")
    if "\r" in outside_quotes:
        raise ContractViolationError(file, "file", "has a line ending other than LF")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        header = next(reader, [])
        if tuple(header) != columns:
            raise ContractViolationError(file, "header", f"is not {','.join(columns)}")
        for number, values in enumerate(reader, start=1):
            if len(values) != len(columns):
                rule = f"has {len(values)} fields, not {len(columns)}"
                raise ContractViolationError(file, f"record {number}", rule)
            yield Fields(file, number, dict(zip(columns, values, strict=True)))
    except csv.Error as exc:
        raise ContractViolationError(file, f"line {reader.line_num}", str(exc)) from exc
