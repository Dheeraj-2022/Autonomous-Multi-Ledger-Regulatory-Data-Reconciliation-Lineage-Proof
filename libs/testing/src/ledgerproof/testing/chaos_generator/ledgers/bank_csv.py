"""``ledgers/bank/bank_b_<account_id>_YYYY-MM.csv`` (contract section 5)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Final

from ledgerproof.core.money import Money
from ledgerproof.testing.chaos_generator import fmt
from ledgerproof.testing.chaos_generator.ledgers.monthly import MonthlyCsv
from ledgerproof.testing.chaos_generator.model import BankLine
from ledgerproof.testing.chaos_generator.reference import BankAccount

COLUMNS: Final = (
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
RATE_PLACES: Final = 10


class BankCsvWriter(MonthlyCsv):
    """Call ``day`` for every calendar day in order: empty months still get a file."""

    def __init__(self, directory: Path, account: BankAccount) -> None:
        super().__init__(
            directory, lambda day: f"bank_b_{account.account_id}_{day:%Y-%m}.csv", COLUMNS
        )
        self._account = account
        self._balance: Money = account.opening_balance

    def day(self, day: date, lines: Sequence[BankLine]) -> None:
        writer = self.writer(day)
        for line in sorted(lines, key=lambda x: x.bank_ref):
            if line.value_date != day or line.account_id != self._account.account_id:
                msg = f"{line.bank_ref} does not belong to {self._account.account_id} on {day}"
                raise ValueError(msg)
            self._balance = self._balance + line.amount
            writer.writerow(
                [
                    line.bank_ref,
                    line.account_id,
                    day.isoformat(),
                    line.value_date.isoformat(),
                    "CR",
                    line.amount.currency.code,
                    fmt.amount(line.amount),
                    line.batch_id,
                    line.merchant_id,
                    "" if line.orig is None else line.orig.currency.code,
                    fmt.optional_amount(line.orig),
                    fmt.optional_fixed(line.rate_applied, RATE_PLACES),
                    f"SETTLEMENT {line.batch_id} {line.merchant_id}",
                    fmt.amount(self._balance),
                ]
            )
