"""A batch after injection: what the later ledgers post, and the labels still to be numbered.

Bank references and journal ids are assigned only when a day is written, so a label is
completed in two steps: the injector fixes what it knows here, and ``record`` adds the refs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import TypeAlias

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.core.money import Money
from ledgerproof.core.taxonomy import SUBTYPE_CATEGORY, SUBTYPE_KEY_KIND, BreakSubtype
from ledgerproof.testing.chaos_generator.inject.record import (
    BreakRecord,
    break_key,
    findings_of,
)
from ledgerproof.testing.chaos_generator.model import (
    BatchTotals,
    GatewayTxn,
    GlLine,
    Settlement,
)
from ledgerproof.testing.chaos_generator.plan import BatchPlan

Params: TypeAlias = Mapping[str, str | int]  # noqa: UP040 -- ADR-0001 addendum 2


@dataclass(frozen=True, slots=True)
class BreakCause:
    """What an injection did: its delta (ADR-0002 section 5), parameters and explanation."""

    subtype: BreakSubtype
    params: Params
    text: str
    delta: Money | None = None
    delta_days: int | None = None
    fx_snapshot_id: str | None = None


@dataclass(frozen=True, slots=True)
class TxnBreak:
    """A transaction-level break on one SALE row."""

    txn: GatewayTxn  # as charged
    journals: int  # GATEWAY_TXN journals posted: 0, 1 or 2
    booked: Money  # the amount each of them posts
    cause: BreakCause

    def record(self, gl_lines: Sequence[GlLine]) -> BreakRecord:
        return _record(
            self.cause,
            self.txn.gateway_txn_id,
            batch_id=self.txn.settlement_batch_id,
            valid_date=self.txn.business_date,
            gateway_txn_ids=(self.txn.gateway_txn_id,),
            bank_refs=(),
            gl_lines=gl_lines,
            exposure=self.txn.gross,
        )


@dataclass(frozen=True, slots=True)
class BatchOutcome:
    """One batch with its breaks applied: the input of every later posting."""

    plan: BatchPlan
    rows: tuple[GatewayTxn, ...]
    refund: GatewayTxn | None  # the unbatched refund netted from the credit
    totals: BatchTotals
    settlement: Settlement
    bank_lines: int  # identical credits: 0 (never credited, and nothing to post), 1 or 2
    fx_date: date  # the settlement journal books the snapshot valid on this date
    txn_breaks: Mapping[str, TxnBreak]  # by gateway_txn_id
    batch_break: BreakCause | None

    @property
    def all_rows(self) -> tuple[GatewayTxn, ...]:
        return self.rows if self.refund is None else (*self.rows, self.refund)

    def record(
        self,
        cause: BreakCause,
        bank_refs: Sequence[str],
        gl_lines: Sequence[GlLine],
        refund_journal_id: str | None,
    ) -> BreakRecord:
        """The batch-level label, once the batch's bank lines and journal are numbered."""
        return _record(
            cause,
            self.plan.batch_id,
            batch_id=self.plan.batch_id,
            valid_date=self.plan.expected_settlement_date,
            gateway_txn_ids=tuple(row.gateway_txn_id for row in self.all_rows),
            bank_refs=bank_refs,
            gl_lines=gl_lines,
            exposure=self.totals.net,
            also_touched=() if refund_journal_id is None else (refund_journal_id,),
        )


def _record(
    cause: BreakCause,
    reference: str,
    *,
    batch_id: str | None,
    valid_date: date,
    gateway_txn_ids: Sequence[str],
    bank_refs: Sequence[str],
    gl_lines: Sequence[GlLine],
    exposure: Money,
    also_touched: Sequence[str] = (),
) -> BreakRecord:
    findings = findings_of(
        cause.subtype,
        delta_amount=None if cause.delta is None else cause.delta.amount,
        delta_currency=None if cause.delta is None else cause.delta.currency.code,
        delta_days=cause.delta_days,
        fx_snapshot_id=cause.fx_snapshot_id,
    )
    winner = findings[0]
    journal_ids = {line.journal_id for line in gl_lines}
    return BreakRecord(
        break_id="",
        break_key=break_key(cause.subtype, reference),
        key_kind=SUBTYPE_KEY_KIND[cause.subtype],
        category=SUBTYPE_CATEGORY[cause.subtype],
        subtype=cause.subtype,
        batch_id=batch_id,
        valid_date=valid_date,
        gateway_txn_ids=tuple(sorted(gateway_txn_ids)),
        bank_line_refs=tuple(sorted(bank_refs)),
        gl_line_refs=tuple(sorted(f"{line.journal_id}:{line.line_no}" for line in gl_lines)),
        delta_amount=winner.delta_amount,
        delta_currency=winner.delta_currency,
        delta_days=winner.delta_days,
        fx_snapshot_id=winner.fx_snapshot_id,
        contributing_findings=findings,
        exposure_amount=exposure.amount,
        exposure_currency=exposure.currency.code,
        touched_refs=tuple(sorted({*gateway_txn_ids, *bank_refs, *journal_ids, *also_touched})),
        root_cause_text=cause.text,
        injection_params=canonical_bytes(dict(cause.params)).decode("utf-8"),
    )
