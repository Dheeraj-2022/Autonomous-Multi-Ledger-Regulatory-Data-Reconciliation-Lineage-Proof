"""From findings to breaks: one per key, with the key's whole footprint (ADR-0002 section 4)."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import localcontext
from pathlib import Path

from ledgerproof.core.money import MONEY_CONTEXT
from ledgerproof.core.taxonomy import CATEGORY_PRECEDENCE, KeyKind
from ledgerproof.testing.oracle.checks import Detection, run_checks
from ledgerproof.testing.oracle.index import LedgerIndex
from ledgerproof.testing.oracle.readers import read_dataset
from ledgerproof.testing.oracle.records import (
    OracleBreak,
    OracleDataset,
    OracleFinding,
    SettlementJournal,
    TxnJournal,
)

__all__ = ["classify", "run_oracle"]


def run_oracle(root: Path) -> tuple[OracleBreak, ...]:
    """Every break of the dataset in ``root``, sorted by ``break_key``."""
    return classify(read_dataset(root))


def classify(dataset: OracleDataset) -> tuple[OracleBreak, ...]:
    detection = run_checks(dataset)
    with localcontext(MONEY_CONTEXT):
        index = LedgerIndex.of(dataset)
    findings: dict[tuple[KeyKind, str], list[OracleFinding]] = {}
    for item in detection.findings:
        findings.setdefault((item.key_kind, item.reference), []).append(item.finding)
    breaks = [
        _txn_break(reference, _ranked(group), index)
        if kind is KeyKind.TXN
        else _batch_break(reference, _ranked(group), index, detection)
        for (kind, reference), group in findings.items()
    ]
    return tuple(sorted(breaks, key=lambda item: item.break_key))


def _ranked(findings: Iterable[OracleFinding]) -> tuple[OracleFinding, ...]:
    """Winner first: C-2 category order, then the checks' table order (A1 ... E1)."""
    return tuple(
        sorted(findings, key=lambda f: (CATEGORY_PRECEDENCE.index(f.category), f.check_id))
    )


def _gl_refs(journals: Iterable[TxnJournal | SettlementJournal]) -> tuple[str, ...]:
    return tuple(
        sorted(
            f"{journal.journal_id}:{line_no}"
            for journal in journals
            for line_no in range(1, journal.line_count + 1)
        )
    )


def _txn_break(txn_id: str, findings: tuple[OracleFinding, ...], index: LedgerIndex) -> OracleBreak:
    winner = findings[0]
    journals = index.txn_journals.get(txn_id, [])
    row = index.rows.get(txn_id)
    if row is None:
        valid_date = min(journal.posting_date for journal in journals)
    else:
        valid_date = row.business_date
    return OracleBreak(
        break_key=f"{KeyKind.TXN}:{txn_id}",
        key_kind=KeyKind.TXN,
        category=winner.category,
        subtype=winner.subtype,
        batch_id=row.settlement.batch_id if row and row.settlement else None,
        valid_date=valid_date,
        gateway_txn_ids=() if row is None else (txn_id,),
        bank_line_refs=(),
        gl_line_refs=_gl_refs(journals),
        delta_amount=winner.delta_amount,
        delta_currency=winner.delta_currency,
        delta_days=winner.delta_days,
        fx_snapshot_id=winner.fx_snapshot_id,
        contributing_findings=findings,
    )


def _batch_break(
    batch_id: str,
    findings: tuple[OracleFinding, ...],
    index: LedgerIndex,
    detection: Detection,
) -> OracleBreak:
    winner = findings[0]
    lines = index.bank_lines.get(batch_id, [])
    journals = index.settlement_journals.get(batch_id, [])
    batch = index.batches.get(batch_id)
    if batch is None:
        txn_ids: list[str] = []
        valid_date = min(
            [line.value_date for line in lines] + [journal.posting_date for journal in journals]
        )
    else:
        txn_ids = [row.gateway_txn_id for row in batch.rows]
        valid_date = batch.expected_date
    if batch_id in detection.attributed:
        txn_ids.append(detection.attributed[batch_id])
    return OracleBreak(
        break_key=f"{KeyKind.BATCH}:{batch_id}",
        key_kind=KeyKind.BATCH,
        category=winner.category,
        subtype=winner.subtype,
        batch_id=None if batch is None else batch_id,
        valid_date=valid_date,
        gateway_txn_ids=tuple(sorted(txn_ids)),
        bank_line_refs=tuple(line.bank_ref for line in lines),
        gl_line_refs=_gl_refs(journals),
        delta_amount=winner.delta_amount,
        delta_currency=winner.delta_currency,
        delta_days=winner.delta_days,
        fx_snapshot_id=winner.fx_snapshot_id,
        contributing_findings=findings,
    )
