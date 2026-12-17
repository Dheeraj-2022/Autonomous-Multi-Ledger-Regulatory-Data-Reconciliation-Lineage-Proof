"""The ledgers grouped by break key, so that every check is a lookup and no scan."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import TypeVar

from ledgerproof.testing.oracle.records import (
    BankLine,
    GatewayRow,
    OracleDataset,
    SettlementJournal,
    TxnJournal,
)

__all__ = ["Batch", "LedgerIndex"]

_T = TypeVar("_T")


@dataclass(slots=True)
class Batch:
    """One settlement batch: its shared facts, its gateway rows and their sums."""

    batch_id: str
    merchant_id: str
    currency: str
    expected_date: date
    rows: list[GatewayRow] = field(default_factory=list)
    gross: Decimal = Decimal("0.00")
    mdr: Decimal = Decimal("0.00")
    gst: Decimal = Decimal("0.00")
    net: Decimal = Decimal("0.00")

    def add(self, row: GatewayRow) -> None:
        self.rows.append(row)
        self.gross += row.gross
        self.mdr += row.mdr
        self.gst += row.gst
        self.net += row.net


@dataclass(frozen=True, slots=True)
class LedgerIndex:
    """Lists are in ascending reference order, so the primary record comes first."""

    rows: Mapping[str, GatewayRow]
    batches: Mapping[str, Batch]
    bank_lines: Mapping[str, list[BankLine]]
    txn_journals: Mapping[str, list[TxnJournal]]
    settlement_journals: Mapping[str, list[SettlementJournal]]

    @classmethod
    def of(cls, dataset: OracleDataset) -> LedgerIndex:
        """Sums are exact only in ``MONEY_CONTEXT``, which the caller sets."""
        return cls(
            rows={row.gateway_txn_id: row for row in dataset.rows},
            batches=_batches(dataset.rows),
            bank_lines=_grouped(
                sorted(dataset.bank_lines, key=lambda line: line.bank_ref),
                lambda line: line.batch_id,
            ),
            txn_journals=_grouped(
                sorted(dataset.txn_journals, key=lambda journal: journal.journal_id),
                lambda journal: journal.reference,
            ),
            settlement_journals=_grouped(
                sorted(dataset.settlement_journals, key=lambda journal: journal.journal_id),
                lambda journal: journal.reference,
            ),
        )


def _batches(rows: Iterable[GatewayRow]) -> dict[str, Batch]:
    batches: dict[str, Batch] = {}
    for row in rows:
        if row.settlement is not None:
            batch_id = row.settlement.batch_id
            batch = batches.get(batch_id)
            if batch is None:
                batch = Batch(batch_id, row.merchant_id, row.currency, row.settlement.expected_date)
                batches[batch_id] = batch
            batch.add(row)
    return batches


# Not a PEP 695 generic: that syntax degrades semgrep's parsing (see core/canonical.py).
def _grouped(  # noqa: UP047
    records: Iterable[_T], key: Callable[[_T], str]
) -> dict[str, list[_T]]:
    groups: dict[str, list[_T]] = {}
    for record in records:
        groups.setdefault(key(record), []).append(record)
    return groups
