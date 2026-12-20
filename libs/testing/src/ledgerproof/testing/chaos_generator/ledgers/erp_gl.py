"""``ledgers/erp/gl_journal_lines_YYYY-MM.csv`` (contract section 6)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Final

from ledgerproof.core.money import Money
from ledgerproof.testing.chaos_generator import fmt
from ledgerproof.testing.chaos_generator.ledgers.monthly import MonthlyCsv
from ledgerproof.testing.chaos_generator.model import GlLine

COLUMNS: Final = (
    "journal_id",
    "line_no",
    "journal_type",
    "posting_date",
    "account_code",
    "account_name",
    "currency",
    "amount",
    "functional_currency",
    "functional_amount",
    "fx_rate",
    "fx_snapshot_id",
    "reference",
    "description",
)
FX_RATE_PLACES: Final = 6


class GlWriter(MonthlyCsv):
    """Call ``day`` for every calendar day in order, with that day's journals in id order."""

    def __init__(self, directory: Path) -> None:
        super().__init__(directory, lambda day: f"gl_journal_lines_{day:%Y-%m}.csv", COLUMNS)

    def day(self, day: date, journals: Sequence[Sequence[GlLine]]) -> None:
        writer = self.writer(day)
        for lines in journals:
            functional = Money.total((line.functional for line in lines), "INR")
            if functional.amount != 0:
                msg = f"journal {lines[0].journal_id} is out of balance by {functional!r}"
                raise ValueError(msg)
            for line in lines:
                if line.posting_date != day:
                    msg = f"journal {line.journal_id} posts on {line.posting_date}, not {day}"
                    raise ValueError(msg)
                writer.writerow(
                    [
                        line.journal_id,
                        str(line.line_no),
                        line.journal_type,
                        day.isoformat(),
                        line.account_code,
                        line.account_name,
                        line.amount.currency.code,
                        fmt.amount(line.amount),
                        line.functional.currency.code,
                        fmt.amount(line.functional),
                        fmt.optional_fixed(line.fx_rate, FX_RATE_PLACES),
                        line.fx_snapshot_id or "",
                        line.reference,
                        line.description,
                    ]
                )
