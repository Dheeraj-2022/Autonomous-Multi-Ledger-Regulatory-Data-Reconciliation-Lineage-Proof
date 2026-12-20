"""Identifier formats. Fixed width, so lexical order equals numeric order (sorting is stable)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Final, TypeAlias

IdMaker: TypeAlias = Callable[[int], str]  # noqa: UP040 -- ADR-0001 addendum 2 (no PEP 695)

_BANK_LETTER: Final = {"A_MT940": "A", "B_CSV": "B"}


def _fixed(prefix: str, width: int) -> IdMaker:
    limit = 10**width - 1

    def make(n: int) -> str:
        if not 1 <= n <= limit:
            msg = f"{prefix} number {n} out of range 1..{limit}"
            raise ValueError(msg)
        return f"{prefix}{n:0{width}d}"

    return make


merchant_id: Final = _fixed("MID", 4)
gateway_txn_id: Final = _fixed("GTX", 10)  # 10M rows fit with room to spare
order_id: Final = _fixed("ORD", 10)
batch_id: Final = _fixed("SB", 8)
journal_id: Final = _fixed("JE", 10)
break_id: Final = _fixed("gt-", 6)  # amendment A3: gt-NNNNNN
doc_id: Final = _fixed("DOC-", 8)


def bank_ref(bank: str, n: int) -> str:
    """Bank line reference: ``BR`` + bank letter + 11 digits."""
    letter = _BANK_LETTER.get(bank)
    if letter is None:
        msg = f"unknown bank {bank!r}"
        raise ValueError(msg)
    return _fixed(f"BR{letter}", 11)(n)


def snapshot_id(currency: str, valid_date: date) -> str:
    """FX snapshot id ``FXS-YYYYMMDD-CCY`` (plan section 5.2)."""
    return f"FXS-{valid_date:%Y%m%d}-{currency}"
