"""``ledgers/bank/bank_a_<account_id>_YYYY-MM.mt940`` (contract section 4).

One statement per business day, empty ones included, with CRLF line endings. Balances
carry over: each opening is the previous closing, the first is the account's opening.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from pathlib import Path
from types import TracebackType
from typing import Self, TextIO

from ledgerproof.core.money import Money
from ledgerproof.testing.chaos_generator import fmt
from ledgerproof.testing.chaos_generator.calendar import BusinessCalendar
from ledgerproof.testing.chaos_generator.model import BankLine
from ledgerproof.testing.chaos_generator.reference import BankAccount

CRLF = "\r\n"
RATE_PLACES = 10


def narrative(line: BankLine) -> str:
    text = f"/SETL/{line.batch_id}/MID/{line.merchant_id}"
    if line.orig is not None and line.rate_applied is not None:
        text += (
            f"/ORIG/{line.orig.currency.code} {fmt.amount(line.orig)}"
            f"/RATE/{fmt.fixed(line.rate_applied, RATE_PLACES)}"
        )
    return text


class Mt940Writer:
    def __init__(self, directory: Path, account: BankAccount, calendar: BusinessCalendar) -> None:
        self._directory = directory
        self._account = account
        self._calendar = calendar
        self._balance = account.opening_balance
        self._number = 0
        self._month: tuple[int, int] | None = None
        self._handle: TextIO | None = None

    def _file_for(self, day: date) -> TextIO:
        if self._handle is None or self._month != (day.year, day.month):
            self.close()
            self._month = (day.year, day.month)
            name = f"bank_a_{self._account.account_id}_{day:%Y-%m}.mt940"
            self._handle = (self._directory / name).open("x", encoding="utf-8", newline="")
        return self._handle

    def day(self, day: date, lines: Sequence[BankLine]) -> None:
        """Write ``day``'s statement (business days only; other days must have no lines)."""
        for line in lines:
            if line.value_date != day or line.account_id != self._account.account_id:
                msg = f"{line.bank_ref} does not belong to {self._account.account_id} on {day}"
                raise ValueError(msg)
        if not self._calendar.is_business_day(day):
            if lines:
                msg = f"bank lines on {day}, which is not a business day"
                raise ValueError(msg)
            return
        self._number += 1
        opening = self._balance
        closing = opening + Money.total((line.amount for line in lines), opening.currency)
        tags = [
            f":20:STM{day:%Y%m%d}",
            f":25:{self._account.account_id}",
            f":28C:{self._number}/1",
            f":60F:C{day:%y%m%d}{opening.currency.code}{fmt.mt940_amount(opening)}",
        ]
        for line in lines:
            tags.append(
                f":61:{line.value_date:%y%m%d}{line.value_date:%m%d}C"
                f"{fmt.mt940_amount(line.amount)}NTRF{line.batch_id}//{line.bank_ref}"
            )
            tags.append(f":86:{narrative(line)}")
        tags.append(f":62F:C{day:%y%m%d}{closing.currency.code}{fmt.mt940_amount(closing)}")
        tags.append("-")
        self._file_for(day).write("".join(tag + CRLF for tag in tags))
        self._balance = closing

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
        self._handle = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()
