"""Reads ``ledgers/bank/`` (bank A: MT940, bank B: CSV) and checks the bank rules of
ADR-0002 section 2.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Final

from ledgerproof.testing.oracle.fields import (
    BANK_B_REF,
    BATCH_ID,
    MERCHANT_ID,
    Ascending,
    Fields,
    expect_names,
    read_csv,
    read_text,
)
from ledgerproof.testing.oracle.records import (
    FOREIGN_CURRENCIES,
    HOME_CURRENCY,
    Bank,
    BankLine,
    ContractViolationError,
    GatewayRow,
    Original,
    Reference,
    month_of,
    round_to_minor,
)

__all__ = ["check_against_batches", "read_bank_lines"]

_DIRECTORY: Final = "ledgers/bank"
_APPLIED_RATE: Final = re.compile(r"-?[0-9]{1,28}\.[0-9]{10}")
_CSV_COLUMNS: Final = (
    "bank_ref",
    "account_id",
    "booking_date",
    "value_date",
    "direction",
    "currency",
    "amount",
    "settlement_ref",
    "merchant_id",
    "orig_currency",
    "orig_amount",
    "fx_rate_applied",
    "narrative",
    "running_balance",
)

# MT940 tags. A balance or amount is unsigned with a decimal comma; ORIG and RATE use a dot.
_TAG_20: Final = re.compile(r":20:STM([0-9]{8})")
_TAG_25: Final = re.compile(r":25:(.+)")
_TAG_28C: Final = re.compile(r":28C:([0-9]+)/1")
_TAG_60F: Final = re.compile(r":60F:C([0-9]{6})INR([0-9]{1,28},[0-9]{2})")
_TAG_61: Final = re.compile(
    r":61:([0-9]{6})([0-9]{4})C([0-9]{1,28},[0-9]{2})NTRF(SB[0-9]{8})//(BRA[0-9]{11})"
)
_TAG_86: Final = re.compile(
    r":86:/SETL/(SB[0-9]{8})/MID/(MID[0-9]{4})"
    r"(?:/ORIG/([A-Z]{3}) ([0-9]{1,28}\.[0-9]{2})/RATE/([0-9]{1,28}\.[0-9]{10}))?"
)
_TAG_62F: Final = re.compile(r":62F:C([0-9]{6})INR([0-9]{1,28},[0-9]{2})")
_END: Final = re.compile(r"-")


def read_bank_lines(root: Path, reference: Reference) -> tuple[BankLine, ...]:
    months = reference.calendar.window_months
    files = {
        bank: [f"{_prefix(bank, reference)}{month}.{extension}" for month in months]
        for bank, extension in ((Bank.A_MT940, "mt940"), (Bank.B_CSV, "csv"))
    }
    expect_names(root, _DIRECTORY, [name for names in files.values() for name in names])
    lines = [
        *_StatementReader(root, reference).read(files[Bank.A_MT940], months),
        *_read_bank_b(root, reference, files[Bank.B_CSV], months),
    ]
    _check_unique_refs(lines, reference)
    return tuple(lines)


def check_against_batches(
    lines: Iterable[BankLine], rows: Iterable[GatewayRow], reference: Reference
) -> None:
    """A line of a batch that exists names that batch's merchant and currency."""
    batches = {row.settlement.batch_id: row for row in rows if row.settlement is not None}
    for line in lines:
        batch = batches.get(line.batch_id)
        if batch is None:
            continue
        if line.merchant_id != batch.merchant_id:
            rule = f"names {line.merchant_id}, but {line.batch_id} is {batch.merchant_id}'s"
            raise _violation(line, reference, rule)
        currency = HOME_CURRENCY if line.original is None else line.original.currency
        if currency != batch.currency:
            rule = f"is a {currency} credit, but {line.batch_id} is in {batch.currency}"
            raise _violation(line, reference, rule)


def _prefix(bank: Bank, reference: Reference) -> str:
    letter = "a" if bank is Bank.A_MT940 else "b"
    return f"bank_{letter}_{reference.accounts[bank].account_id}_"


def _violation(line: BankLine, reference: Reference, rule: str) -> ContractViolationError:
    extension = "mt940" if line.bank is Bank.A_MT940 else "csv"
    name = f"{_prefix(line.bank, reference)}{month_of(line.value_date)}.{extension}"
    return ContractViolationError(f"{_DIRECTORY}/{name}", line.bank_ref, rule)


def _check_unique_refs(lines: Iterable[BankLine], reference: Reference) -> None:
    seen: set[str] = set()
    for line in lines:
        if line.bank_ref in seen:
            raise _violation(line, reference, "bank_ref repeats")
        seen.add(line.bank_ref)


def _credit_problem(line: BankLine, reference: Reference) -> str | None:
    """The first rule about a credit by itself that ``line`` breaks, for either bank.

    A foreign credit needs no snapshot lookup here: its value date is a business day, and
    ``fx_snapshots.csv`` has been checked to cover every one.
    """
    calendar = reference.calendar
    if not calendar.window_start <= line.value_date <= calendar.window_end:
        return "value_date is outside the statement window"
    if not calendar.is_business_day(line.value_date):
        return "value_date is not a business day"
    if line.amount <= 0:
        return "amount is not positive"
    return None if line.original is None else _original_problem(line.amount, line.original)


def _original_problem(credited: Decimal, original: Original) -> str | None:
    if original.currency not in FOREIGN_CURRENCIES:
        return f"original currency {original.currency!r} is not a foreign ledger currency"
    if original.amount <= 0 or original.rate <= 0:
        return "original amount or applied rate is not positive"
    if credited != round_to_minor(original.amount * original.rate, HOME_CURRENCY):
        return "amount is not the original amount x the applied rate, rounded half-even"
    return None


# ------------------------------------------------------------------------ bank B: CSV


def _read_bank_b(
    root: Path, reference: Reference, names: list[str], months: Iterable[str]
) -> list[BankLine]:
    account = reference.accounts[Bank.B_CSV]
    balance = account.opening_balance
    lines: list[BankLine] = []
    for name, month in zip(names, months, strict=True):
        order = Ascending()
        for record in read_csv(root, f"{_DIRECTORY}/{name}", _CSV_COLUMNS):
            line = _csv_line(record, account.account_id)
            order.follow(record, (line.value_date.isoformat(), line.bank_ref))
            record.require(
                month_of(line.value_date) == month, "booking_date is not in the file's month"
            )
            problem = _credit_problem(line, reference)
            record.require(problem is None, problem or "")
            balance += line.amount
            record.require(
                record.amount("running_balance", HOME_CURRENCY) == balance,
                f"running_balance does not add up to {balance}",
            )
            lines.append(line)
    return lines


def _csv_line(record: Fields, account_id: str) -> BankLine:
    record.require(record.text("account_id") == account_id, "account_id is not bank B's")
    value_date = record.day("value_date")
    record.require(record.day("booking_date") == value_date, "booking_date is not value_date")
    record.one_of("direction", ("CR",))
    record.one_of("currency", (HOME_CURRENCY,))
    batch_id = record.id("settlement_ref", BATCH_ID)
    merchant_id = record.id("merchant_id", MERCHANT_ID)
    record.require(
        record.text("narrative") == f"SETTLEMENT {batch_id} {merchant_id}",
        "narrative is not SETTLEMENT <batch_id> <merchant_id>",
    )
    return BankLine(
        bank_ref=record.id("bank_ref", BANK_B_REF),
        bank=Bank.B_CSV,
        value_date=value_date,
        amount=record.amount("amount", HOME_CURRENCY),
        batch_id=batch_id,
        merchant_id=merchant_id,
        original=_csv_original(record),
    )


def _csv_original(record: Fields) -> Original | None:
    columns = ("orig_currency", "orig_amount", "fx_rate_applied")
    empty = [record.is_empty(column) for column in columns]
    if all(empty):
        return None
    record.require(not any(empty), f"has some but not all of {', '.join(columns)}")
    currency = record.one_of("orig_currency", FOREIGN_CURRENCIES)
    return Original(
        currency,
        record.amount("orig_amount", currency),
        record.rate("fx_rate_applied", _APPLIED_RATE),
    )


# ---------------------------------------------------------------------- bank A: MT940


class _StatementReader:
    """Reads bank A's statements in sequence, across the month files."""

    def __init__(self, root: Path, reference: Reference) -> None:
        self._root = root
        self._reference = reference
        self._account = reference.accounts[Bank.A_MT940]
        self._balance = self._account.opening_balance
        self._number = 0
        self._file = ""
        self._text: list[str] = []
        self._position = 0

    def read(self, names: list[str], months: Iterable[str]) -> list[BankLine]:
        calendar = self._reference.calendar
        lines: list[BankLine] = []
        for name, month in zip(names, months, strict=True):
            self._open(f"{_DIRECTORY}/{name}")
            for day in calendar.business_days:
                in_window = calendar.window_start <= day <= calendar.window_end
                if in_window and month_of(day) == month:
                    lines.extend(self._statement(day))
            if self._position < len(self._text):
                raise self._violation("continues after the month's last business day")
        return lines

    def _open(self, file: str) -> None:
        self._file = file
        self._position = 0
        self._text = []
        text = read_text(self._root, file)
        if text:
            *self._text, rest = text.split("\r\n")
            if rest or "\r" in "".join(self._text) or "\n" in "".join(self._text):
                raise ContractViolationError(file, "file", "has a line ending other than CRLF")

    def _violation(self, rule: str) -> ContractViolationError:
        return ContractViolationError(self._file, f"line {self._position + 1}", rule)

    def _require(self, condition: bool, rule: str) -> None:
        if not condition:
            raise self._violation(rule)

    def _take(self, tag: re.Pattern[str], expected: str) -> re.Match[str]:
        """Match the next line; on success the reader moves on after the caller's checks."""
        at_end = self._position >= len(self._text)
        line = "" if at_end else self._text[self._position]
        match = tag.fullmatch(line)
        if match is None:
            raise self._violation(f"{line!r} is not {expected}")
        return match

    def _statement(self, day: date) -> list[BankLine]:
        long_date = day.isoformat().replace("-", "")
        short_date = long_date[2:]
        head = self._take(_TAG_20, f"the :20: of the statement for business day {day}")
        self._require(head[1] == long_date, f"the next statement is not business day {day}'s")
        self._position += 1
        account = self._take(_TAG_25, "a :25: account line")
        self._require(account[1] == self._account.account_id, ":25: is not bank A's account")
        self._position += 1
        self._number += 1
        number = self._take(_TAG_28C, "a :28C: <n>/1 line")
        self._require(number[1] == str(self._number), f":28C: is not number {self._number}")
        self._position += 1
        opening = self._take(_TAG_60F, "a :60F: credit balance in INR")
        self._require(opening[1] == short_date, ":60F: date is not the statement date")
        self._require(
            _comma_amount(opening[2]) == self._balance,
            f"opening balance is not the previous closing {self._balance}",
        )
        self._position += 1
        lines: list[BankLine] = []
        while self._position < len(self._text) and self._text[self._position][:4] == ":61:":
            lines.append(self._entry(day))
        closing = self._take(_TAG_62F, "a :61: line or a :62F: credit balance in INR")
        self._require(closing[1] == short_date, ":62F: date is not the statement date")
        self._balance += sum((line.amount for line in lines), Decimal(0))
        self._require(
            _comma_amount(closing[2]) == self._balance,
            f"closing balance is not opening plus the lines ({self._balance})",
        )
        self._position += 1
        self._take(_END, "the closing '-' of the statement")
        self._position += 1
        return lines

    def _entry(self, day: date) -> BankLine:
        short_date = day.isoformat().replace("-", "")[2:]
        entry = self._take(_TAG_61, "a :61: credit line")
        self._require(entry[1] == short_date, ":61: value date is not the statement date")
        self._require(entry[2] == short_date[2:], ":61: entry date is not its value date")
        self._position += 1
        details = self._take(_TAG_86, "a whole :86: line")
        self._require(details[1] == entry[4], ":86: batch is not the :61: customer reference")
        original = None
        if details[3] is not None:
            original = Original(details[3], Decimal(details[4]), Decimal(details[5]))
        line = BankLine(
            bank_ref=entry[5],
            bank=Bank.A_MT940,
            value_date=day,
            amount=_comma_amount(entry[3]),
            batch_id=entry[4],
            merchant_id=details[2],
            original=original,
        )
        problem = _credit_problem(line, self._reference)
        if problem is not None:
            raise ContractViolationError(self._file, line.bank_ref, problem)
        self._position += 1
        return line


def _comma_amount(text: str) -> Decimal:
    return Decimal(text.replace(",", "."))
