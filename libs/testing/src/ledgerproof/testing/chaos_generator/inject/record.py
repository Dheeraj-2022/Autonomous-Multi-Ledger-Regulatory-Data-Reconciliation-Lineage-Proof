"""Ground truth of one injected break, as the manifest stores it (docs/contracts/manifest.v1.md).

The fields up to ``contributing_findings`` are ADR-0002 section 4: what a reconciler that
follows the ADR must report. The rest describes the injection itself and is never an input
to reconciliation.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Final

from ledgerproof.core.taxonomy import (
    SUBTYPE_CATEGORY,
    SUBTYPE_KEY_KIND,
    BreakCategory,
    BreakSubtype,
    KeyKind,
)
from ledgerproof.testing.chaos_generator import ids
from ledgerproof.testing.chaos_generator.model import GenerationError

_S = BreakSubtype

#: ADR-0002 section 5, "Found by": the checks that see each sub-type, winner first (G5).
FOUND_BY: Final[Mapping[BreakSubtype, tuple[tuple[str, BreakSubtype], ...]]] = {
    _S.SETTLEMENT_LAG_T_PLUS_2: (("C3", _S.SETTLEMENT_LAG_T_PLUS_2),),
    _S.SETTLEMENT_LAG_CROSS_MONTH: (("C3", _S.SETTLEMENT_LAG_CROSS_MONTH),),
    _S.MDR_RATE_CHANGE_UNANNOUNCED: (("B1", _S.MDR_RATE_CHANGE_UNANNOUNCED),),
    _S.GST_ROUNDING: (("B2", _S.GST_ROUNDING),),
    _S.FX_SPREAD_BEYOND_TOLERANCE: (("C4", _S.FX_SPREAD_BEYOND_TOLERANCE),),
    _S.FX_SNAPSHOT_MISMATCH: (("D3", _S.FX_SNAPSHOT_MISMATCH),),
    _S.DUPLICATE_GL_POSTING: (("A2", _S.DUPLICATE_GL_POSTING),),
    _S.DUPLICATE_BANK_LINE: (("C2", _S.DUPLICATE_BANK_LINE),),
    _S.MISSING_GL_LEG: (("A1", _S.MISSING_GL_LEG),),
    _S.MISSING_BANK_LEG: (("C1", _S.MISSING_BANK_LEG), ("D1", _S.MISSING_GL_LEG)),
    _S.PARTIAL_REFUND_NETTED: (("C5", _S.PARTIAL_REFUND_NETTED),),
    _S.UNEXPLAINED_AMOUNT_DELTA: (("A3", _S.UNEXPLAINED_AMOUNT_DELTA),),
}


class InjectionOverlapError(GenerationError):
    """Two breaks touch the same gateway row, bank line or GL journal (amendment A2)."""


@dataclass(frozen=True, slots=True)
class FindingRecord:
    """One element of ``contributing_findings`` (ADR-0002 section 4.1)."""

    check_id: str
    category: BreakCategory
    subtype: BreakSubtype
    delta_amount: Decimal | None
    delta_currency: str | None
    delta_days: int | None
    fx_snapshot_id: str | None


@dataclass(frozen=True, slots=True)
class BreakRecord:
    break_id: str  # "" until number_breaks
    break_key: str
    key_kind: KeyKind
    category: BreakCategory
    subtype: BreakSubtype
    batch_id: str | None
    valid_date: date
    gateway_txn_ids: tuple[str, ...]
    bank_line_refs: tuple[str, ...]
    gl_line_refs: tuple[str, ...]
    delta_amount: Decimal | None
    delta_currency: str | None
    delta_days: int | None
    fx_snapshot_id: str | None
    contributing_findings: tuple[FindingRecord, ...]
    exposure_amount: Decimal
    exposure_currency: str
    touched_refs: tuple[str, ...]
    root_cause_text: str
    injection_params: str  # canonical JSON
    evidence_doc_ids: tuple[str, ...] = ()


def findings_of(
    subtype: BreakSubtype,
    *,
    delta_amount: Decimal | None = None,
    delta_currency: str | None = None,
    delta_days: int | None = None,
    fx_snapshot_id: str | None = None,
) -> tuple[FindingRecord, ...]:
    """The findings of an injected ``subtype``; they all carry the same delta."""
    return tuple(
        FindingRecord(
            check_id=check_id,
            category=SUBTYPE_CATEGORY[found_as],
            subtype=found_as,
            delta_amount=delta_amount,
            delta_currency=delta_currency,
            delta_days=delta_days,
            fx_snapshot_id=fx_snapshot_id,
        )
        for check_id, found_as in FOUND_BY[subtype]
    )


def break_key(subtype: BreakSubtype, reference: str) -> str:
    return f"{SUBTYPE_KEY_KIND[subtype].value}:{reference}"


def number_breaks(records: Iterable[BreakRecord]) -> tuple[BreakRecord, ...]:
    """Records in ``break_key`` order with ids ``gt-000001``, ...; refuses any overlap (A2)."""
    ordered = sorted(records, key=lambda record: record.break_key)
    owner: dict[str, int] = {}
    for position, record in enumerate(ordered):
        for ref in record.touched_refs:
            other = owner.setdefault(ref, position)
            if other != position:
                msg = f"{ref} is touched by {ordered[other].break_key} and {record.break_key}"
                raise InjectionOverlapError(msg)
    return tuple(replace(r, break_id=ids.break_id(n)) for n, r in enumerate(ordered, 1))
