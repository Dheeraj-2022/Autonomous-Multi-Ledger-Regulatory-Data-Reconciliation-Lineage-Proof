"""Break taxonomy: 7 categories (C-1), 12 injected sub-types, and C-2 precedence.

The sub-type -> (category, key kind) table is ADR-0002 section 5. Each sub-type maps to
exactly one category; the generator injects by sub-type, and the matcher and oracle
classify by category. The key kind is the injected one: a fallback finding (ADR-0002
section 3) can carry the other kind.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Final

__all__ = [
    "CATEGORY_PRECEDENCE",
    "SUBTYPE_CATEGORY",
    "SUBTYPE_KEY_KIND",
    "BreakCategory",
    "BreakSubtype",
    "KeyKind",
    "highest_precedence",
]


class BreakCategory(StrEnum):
    """The 7 break categories of C-1, in the order C-1 lists them."""

    TIMING_DIFFERENCE = "TIMING_DIFFERENCE"
    FEE_OR_TAX_VARIANCE = "FEE_OR_TAX_VARIANCE"
    FX_VARIANCE = "FX_VARIANCE"
    DUPLICATE_POSTING = "DUPLICATE_POSTING"
    MISSING_LEG = "MISSING_LEG"
    AMOUNT_MISMATCH = "AMOUNT_MISMATCH"
    UNEXPLAINED_BREAK = "UNEXPLAINED_BREAK"


class BreakSubtype(StrEnum):
    """The 12 injected break scenarios, spelled exactly as in the L00 brief."""

    SETTLEMENT_LAG_T_PLUS_2 = "settlement_lag_T+2"
    SETTLEMENT_LAG_CROSS_MONTH = "settlement_lag_cross_month"
    MDR_RATE_CHANGE_UNANNOUNCED = "mdr_rate_change_unannounced"
    GST_ROUNDING = "gst_rounding"
    FX_SPREAD_BEYOND_TOLERANCE = "fx_spread_beyond_tolerance"
    FX_SNAPSHOT_MISMATCH = "fx_snapshot_mismatch"
    DUPLICATE_GL_POSTING = "duplicate_gl_posting"
    DUPLICATE_BANK_LINE = "duplicate_bank_line"
    MISSING_GL_LEG = "missing_gl_leg"
    MISSING_BANK_LEG = "missing_bank_leg"
    PARTIAL_REFUND_NETTED = "partial_refund_netted"
    UNEXPLAINED_AMOUNT_DELTA = "unexplained_amount_delta"


class KeyKind(StrEnum):
    """What a break is keyed on: one gateway transaction, or one settlement batch."""

    TXN = "TXN"
    BATCH = "BATCH"


_C = BreakCategory
_S = BreakSubtype

SUBTYPE_CATEGORY: Final[Mapping[BreakSubtype, BreakCategory]] = MappingProxyType(
    {
        _S.SETTLEMENT_LAG_T_PLUS_2: _C.TIMING_DIFFERENCE,
        _S.SETTLEMENT_LAG_CROSS_MONTH: _C.TIMING_DIFFERENCE,
        _S.MDR_RATE_CHANGE_UNANNOUNCED: _C.FEE_OR_TAX_VARIANCE,
        _S.GST_ROUNDING: _C.FEE_OR_TAX_VARIANCE,
        _S.FX_SPREAD_BEYOND_TOLERANCE: _C.FX_VARIANCE,
        _S.FX_SNAPSHOT_MISMATCH: _C.FX_VARIANCE,
        _S.DUPLICATE_GL_POSTING: _C.DUPLICATE_POSTING,
        _S.DUPLICATE_BANK_LINE: _C.DUPLICATE_POSTING,
        _S.MISSING_GL_LEG: _C.MISSING_LEG,
        _S.MISSING_BANK_LEG: _C.MISSING_LEG,
        _S.PARTIAL_REFUND_NETTED: _C.AMOUNT_MISMATCH,
        _S.UNEXPLAINED_AMOUNT_DELTA: _C.UNEXPLAINED_BREAK,
    }
)

SUBTYPE_KEY_KIND: Final[Mapping[BreakSubtype, KeyKind]] = MappingProxyType(
    {
        _S.SETTLEMENT_LAG_T_PLUS_2: KeyKind.BATCH,
        _S.SETTLEMENT_LAG_CROSS_MONTH: KeyKind.BATCH,
        _S.MDR_RATE_CHANGE_UNANNOUNCED: KeyKind.BATCH,
        _S.GST_ROUNDING: KeyKind.TXN,
        _S.FX_SPREAD_BEYOND_TOLERANCE: KeyKind.BATCH,
        _S.FX_SNAPSHOT_MISMATCH: KeyKind.BATCH,
        _S.DUPLICATE_GL_POSTING: KeyKind.TXN,
        _S.DUPLICATE_BANK_LINE: KeyKind.BATCH,
        _S.MISSING_GL_LEG: KeyKind.TXN,
        _S.MISSING_BANK_LEG: KeyKind.BATCH,
        _S.PARTIAL_REFUND_NETTED: KeyKind.BATCH,
        _S.UNEXPLAINED_AMOUNT_DELTA: KeyKind.TXN,
    }
)

CATEGORY_PRECEDENCE: Final[tuple[BreakCategory, ...]] = (
    _C.DUPLICATE_POSTING,
    _C.MISSING_LEG,
    _C.TIMING_DIFFERENCE,
    _C.FX_VARIANCE,
    _C.FEE_OR_TAX_VARIANCE,
    _C.AMOUNT_MISMATCH,
    _C.UNEXPLAINED_BREAK,
)
"""C-2: when several categories apply to one break, the earliest in this tuple wins."""

_RANK: Final[Mapping[BreakCategory, int]] = MappingProxyType(
    {category: rank for rank, category in enumerate(CATEGORY_PRECEDENCE)}
)


def highest_precedence(categories: Iterable[BreakCategory]) -> BreakCategory:
    """Return the C-2 winner among the categories that apply to one break."""
    candidates = list(categories)
    if not candidates:
        msg = "highest_precedence needs at least one category"
        raise ValueError(msg)
    return min(candidates, key=_RANK.__getitem__)
