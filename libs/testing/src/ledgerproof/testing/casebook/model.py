"""What a case is, and the notation its expected breaks are written in."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType
from typing import Final

from ledgerproof.core.taxonomy import BreakCategory, BreakSubtype, KeyKind
from ledgerproof.testing.casebook.files import Dataset

__all__ = [
    "DUP_BANK",
    "DUP_GL",
    "FX_SNAPSHOT",
    "FX_SPREAD",
    "GST_ROUNDING",
    "LAG_CROSS_MONTH",
    "LAG_SAME_MONTH",
    "MDR_CHANGE",
    "NETTED_REFUND",
    "NO_BANK",
    "NO_GL",
    "UNEXPLAINED",
    "Case",
    "ExpectedBreak",
    "ExpectedFinding",
    "bra",
    "brb",
    "brk",
    "found",
    "gtx",
    "index_cases",
    "je",
]

_C, _S = BreakCategory, BreakSubtype
#: (category, sub-type) pairs, typed from the table of ADR-0002 section 3.
LAG_SAME_MONTH: Final = (_C.TIMING_DIFFERENCE, _S.SETTLEMENT_LAG_T_PLUS_2)
LAG_CROSS_MONTH: Final = (_C.TIMING_DIFFERENCE, _S.SETTLEMENT_LAG_CROSS_MONTH)
MDR_CHANGE: Final = (_C.FEE_OR_TAX_VARIANCE, _S.MDR_RATE_CHANGE_UNANNOUNCED)
GST_ROUNDING: Final = (_C.FEE_OR_TAX_VARIANCE, _S.GST_ROUNDING)
FX_SPREAD: Final = (_C.FX_VARIANCE, _S.FX_SPREAD_BEYOND_TOLERANCE)
FX_SNAPSHOT: Final = (_C.FX_VARIANCE, _S.FX_SNAPSHOT_MISMATCH)
DUP_GL: Final = (_C.DUPLICATE_POSTING, _S.DUPLICATE_GL_POSTING)
DUP_BANK: Final = (_C.DUPLICATE_POSTING, _S.DUPLICATE_BANK_LINE)
NO_GL: Final = (_C.MISSING_LEG, _S.MISSING_GL_LEG)
NO_BANK: Final = (_C.MISSING_LEG, _S.MISSING_BANK_LEG)
NETTED_REFUND: Final = (_C.AMOUNT_MISMATCH, _S.PARTIAL_REFUND_NETTED)
UNEXPLAINED: Final = (_C.UNEXPLAINED_BREAK, _S.UNEXPLAINED_AMOUNT_DELTA)


@dataclass(frozen=True, slots=True)
class ExpectedFinding:
    """One finding of a break (ADR-0002 section 4.1)."""

    check_id: str  # "A1" .. "E1"
    category: BreakCategory
    subtype: BreakSubtype
    delta_amount: Decimal | None
    delta_currency: str | None
    delta_days: int | None
    fx_snapshot_id: str | None


@dataclass(frozen=True, slots=True)
class ExpectedBreak:
    """One break with its whole footprint (ADR-0002 sections 4.1 to 4.3)."""

    break_key: str
    key_kind: KeyKind
    category: BreakCategory
    subtype: BreakSubtype
    batch_id: str | None
    valid_date: date
    gateway_txn_ids: tuple[str, ...]  # sorted (ADR 4.2)
    bank_line_refs: tuple[str, ...]
    gl_line_refs: tuple[str, ...]  # "journal_id:line_no"
    delta_amount: Decimal | None
    delta_currency: str | None
    delta_days: int | None
    fx_snapshot_id: str | None
    contributing_findings: tuple[ExpectedFinding, ...]  # winner first (ADR 4.1)


@dataclass(frozen=True, slots=True)
class Case:
    """A hand-written dataset and the breaks ADR-0002 requires for it."""

    name: str  # "subtype/gst_rounding", "collision/04", ...
    pins: str  # the ADR rule or matrix row it pins
    expected: tuple[ExpectedBreak, ...]  # sorted by break_key; () for clean data
    dataset: Dataset

    def write(self, root: Path) -> None:
        """Write the complete dataset directory."""
        self.dataset.write(root)


def index_cases(cases: Iterable[Case]) -> Mapping[str, Case]:
    """The cases by name, read-only. A repeated name would silently hide a case."""
    by_name: dict[str, Case] = {}
    for case in cases:
        if case.name in by_name:
            msg = f"duplicate case name {case.name!r}"
            raise ValueError(msg)
        by_name[case.name] = case
    return MappingProxyType(by_name)


def found(
    check_id: str,
    kind: tuple[BreakCategory, BreakSubtype],
    delta: str | None = None,
    *,
    days: int | None = None,
    snapshot: str | None = None,
) -> ExpectedFinding:
    """A finding; ``delta`` is written "-2.95 INR"."""
    amount, currency = delta.split(" ") if delta else (None, None)
    return ExpectedFinding(
        check_id=check_id,
        category=kind[0],
        subtype=kind[1],
        delta_amount=None if amount is None else Decimal(amount),
        delta_currency=currency,
        delta_days=days,
        fx_snapshot_id=snapshot,
    )


def brk(
    key: str,
    batch_id: str | None,
    valid_date: str,
    *findings: ExpectedFinding,
    txns: tuple[str, ...] = (),
    bank: tuple[str, ...] = (),
    gl: tuple[str, ...] = (),
) -> ExpectedBreak:
    """A break with its findings, winner first. Its own fields are the winner's (ADR 4.1)."""
    winner = findings[0]
    return ExpectedBreak(
        break_key=key,
        key_kind=KeyKind(key.partition(":")[0]),
        category=winner.category,
        subtype=winner.subtype,
        batch_id=batch_id,
        valid_date=date.fromisoformat(valid_date),
        gateway_txn_ids=txns,
        bank_line_refs=bank,
        gl_line_refs=gl,
        delta_amount=winner.delta_amount,
        delta_currency=winner.delta_currency,
        delta_days=winner.delta_days,
        fx_snapshot_id=winner.fx_snapshot_id,
        contributing_findings=findings,
    )


def gtx(*numbers: int) -> tuple[str, ...]:
    return tuple(f"GTX{n:010d}" for n in numbers)


def bra(*numbers: int) -> tuple[str, ...]:
    return tuple(f"BRA{n:011d}" for n in numbers)


def brb(*numbers: int) -> tuple[str, ...]:
    return tuple(f"BRB{n:011d}" for n in numbers)


def je(number: int, lines: int) -> tuple[str, ...]:
    """The refs of lines 1 to ``lines`` of one journal."""
    return tuple(f"JE{number:010d}:{i}" for i in range(1, lines + 1))
