"""Short forms for the edge cases, which vary one field of a shared batch at a time.

Defaults are the literals of the clean batches in ``ledgers``; a case passes what it changes.
"""

from __future__ import annotations

from ledgerproof.testing.casebook.model import (
    ExpectedBreak,
    ExpectedFinding,
    bra,
    brb,
    brk,
    gtx,
    je,
)
from ledgerproof.testing.casebook.records import (
    BankLine,
    Journal,
    credit_a,
    fx_settlement,
    inr_settlement,
)

__all__ = [
    "eur_break",
    "inr_a_break",
    "inr_a_credit",
    "inr_a_settled",
    "usd_break",
    "usd_settled",
]


def inr_a_break(
    *findings: ExpectedFinding,
    txns: tuple[str, ...] = gtx(1, 2),
    bank: tuple[str, ...] = bra(1),
    gl: tuple[str, ...] = je(3, 4),
) -> ExpectedBreak:
    """A break on batch SB00000001 (``inr_a_rows``)."""
    key, batch_id = "BATCH:SB00000001", "SB00000001"
    return brk(key, batch_id, "2026-01-06", *findings, txns=txns, bank=bank, gl=gl)


def inr_a_credit(amount: str, day: str = "2026-01-06", *, number: int = 1) -> BankLine:
    return credit_a(number, 1, "MID0001", day, amount)


def inr_a_settled(
    bank: str,
    fees: tuple[str, str] = ("30.00", "5.40"),
    *,
    day: str = "2026-01-06",
    account: str = "1101",
    clearing: str = "-1500.00",
    residual: tuple[str, str] | None = None,
) -> Journal:
    """Journal 3, the settlement of batch SB00000001."""
    return inr_settlement(
        3, 1, day, bank=(account, bank), fees=fees, clearing=clearing, residual=residual
    )


def usd_break(*findings: ExpectedFinding) -> ExpectedBreak:
    """A break on batch SB00000003 (``usd_rows``) with one credit and one settlement journal."""
    key, batch_id = "BATCH:SB00000003", "SB00000003"
    gl = je(23, 5)
    return brk(key, batch_id, "2026-01-06", *findings, txns=gtx(21, 22), bank=brb(3), gl=gl)


def usd_settled(
    residual: tuple[str, str],
    *,
    day: str = "2026-01-06",
    bank: str = "28363.71",
    fx: tuple[str, str, str] = ("USD", "83.250000", "FXS-20260106-USD"),
    mdr: tuple[str, str] = ("7.70", "641.02"),
    gst: tuple[str, str] = ("1.39", "115.72"),
    clearing: tuple[str, str] = ("-350.00", "-29050.00"),
) -> Journal:
    """Journal 23, the settlement of batch SB00000003."""
    return fx_settlement(
        23,
        3,
        day,
        bank=("1102", bank),
        fx=fx,
        mdr=mdr,
        gst=gst,
        clearing=clearing,
        residual=residual,
    )


def eur_break(*findings: ExpectedFinding) -> ExpectedBreak:
    """A break on batch SB00000004 (``eur_rows``) with one credit and one settlement journal."""
    key, batch_id = "BATCH:SB00000004", "SB00000004"
    gl = je(33, 5)
    return brk(key, batch_id, "2026-01-07", *findings, txns=gtx(31, 32), bank=bra(4), gl=gl)
