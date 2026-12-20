"""The ledger records of a casebook dataset, and short constructors for them.

Every amount, rate and date is the literal string that ends up in the file: nothing here
multiplies, adds or rounds. The constructors only pad ids and fill what the contract fixes
(the second line of a transaction journal, the INR rate, empty fields).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Final, NamedTuple

__all__ = [
    "BankLine",
    "GatewayRow",
    "Journal",
    "JournalLine",
    "Terms",
    "batch",
    "credit_a",
    "credit_b",
    "fx_settlement",
    "fx_txn",
    "inr_settlement",
    "inr_txn",
    "refund",
    "sale",
    "unbatched",
]

INR_RATE: Final = "1.000000"


@dataclass(frozen=True, slots=True)
class GatewayRow:
    number: int
    gross: str
    bps: int
    mdr: str
    gst: str
    net: str
    refund_of: int | None = None
    at: str | None = None  # txn_time_utc; default 05:00 UTC + `number` minutes
    merchant_id: str = ""
    method: str = ""
    day: str = ""  # business date
    currency: str = ""
    batch: int | None = None
    due: str = ""  # expected settlement date; empty for an unbatched refund


def sale(
    number: int, gross: str, bps: int, rest: tuple[str, str, str], *, at: str | None = None
) -> GatewayRow:
    """A sale; ``rest`` is (MDR fee, GST on it, net amount)."""
    return GatewayRow(number, gross, bps, *rest, at=at)


def refund(
    number: int, of: int, gross: str, *, bps: int = 0, rest: tuple[str, str, str] | None = None
) -> GatewayRow:
    """A refund of sale ``of``. Without ``rest`` it has no fees, so its net is its gross."""
    return GatewayRow(number, gross, bps, *(rest or ("0.00", "0.00", gross)), refund_of=of)


class Terms(NamedTuple):
    """What every row of one settlement batch shares."""

    batch: int
    merchant_id: str
    method: str
    currency: str
    day: str
    due: str


def batch(terms: Terms, *rows: GatewayRow) -> tuple[GatewayRow, ...]:
    """Put ``rows`` in one settlement batch."""
    return tuple(
        replace(
            row,
            merchant_id=terms.merchant_id,
            method=terms.method,
            currency=terms.currency,
            day=terms.day,
            batch=terms.batch,
            due=terms.due,
        )
        for row in rows
    )


def unbatched(number: int, of: int, gross: str, terms: tuple[str, str, str, str]) -> GatewayRow:
    """A refund in no settlement batch; ``terms`` is (merchant, method, currency, day)."""
    merchant_id, method, currency, day = terms
    return replace(
        refund(number, of, gross),
        merchant_id=merchant_id,
        method=method,
        currency=currency,
        day=day,
    )


@dataclass(frozen=True, slots=True)
class BankLine:
    bank: str  # "A" or "B"
    number: int
    batch: int
    merchant_id: str
    day: str
    amount: str
    currency: str = ""
    orig: str = ""
    rate: str = ""


def credit_a(
    number: int,
    batch: int,
    merchant_id: str,
    day: str,
    amount: str,
    *,
    orig: tuple[str, str, str] = ("", "", ""),
) -> BankLine:
    """A credit at bank A (MT940). ``orig`` is (currency, original amount, rate applied)."""
    return BankLine("A", number, batch, merchant_id, day, amount, *orig)


def credit_b(
    number: int,
    batch: int,
    merchant_id: str,
    day: str,
    amount: str,
    *,
    orig: tuple[str, str, str] = ("", "", ""),
) -> BankLine:
    """A credit at bank B (CSV)."""
    return BankLine("B", number, batch, merchant_id, day, amount, *orig)


@dataclass(frozen=True, slots=True)
class JournalLine:
    account: str
    currency: str
    amount: str
    functional: str
    rate: str = INR_RATE
    snapshot: str = ""


@dataclass(frozen=True, slots=True)
class Journal:
    number: int
    kind: str
    day: str
    reference: str
    lines: tuple[JournalLine, ...]


def _opposite(amount: str) -> str:
    return amount[1:] if amount.startswith("-") else f"-{amount}"


def fx_txn(
    number: int, txn: int, day: str, amounts: tuple[str, str], *, fx: tuple[str, str, str]
) -> Journal:
    """A GATEWAY_TXN journal: `1200` as given, `4000` with the opposite signs.

    ``amounts`` is (amount, functional INR); ``fx`` is (currency, rate, snapshot id).
    """
    amount, functional = amounts
    currency, rate, snapshot = fx
    lines = (
        JournalLine("1200", currency, amount, functional, rate, snapshot),
        JournalLine("4000", currency, _opposite(amount), _opposite(functional), rate, snapshot),
    )
    return Journal(number, "GATEWAY_TXN", day, f"GTX{txn:010d}", lines)


def inr_txn(number: int, txn: int, day: str, amount: str) -> Journal:
    return fx_txn(number, txn, day, (amount, amount), fx=("INR", INR_RATE, ""))


def fx_settlement(
    number: int,
    batch: int,
    day: str,
    *,
    bank: tuple[str, str],
    fx: tuple[str, str, str],
    mdr: tuple[str, str],
    gst: tuple[str, str],
    clearing: tuple[str, str],
    residual: tuple[str, str] | None = None,
    gst_fx: tuple[str, str] | None = None,
) -> Journal:
    """A SETTLEMENT journal.

    ``bank`` and ``residual`` are (account, INR amount); ``fx`` is (currency, rate, snapshot
    id) of lines 2 to 4; ``mdr``, ``gst`` and ``clearing`` are (amount, functional INR).
    ``gst_fx`` overrides the `1300` line's (rate, snapshot id).
    """
    currency, rate, snapshot = fx
    lines = [
        JournalLine(bank[0], "INR", bank[1], bank[1]),
        JournalLine("5100", currency, *mdr, rate, snapshot),
        JournalLine("1300", currency, *gst, *(gst_fx or (rate, snapshot))),
        JournalLine("1200", currency, *clearing, "", ""),
    ]
    if residual is not None:
        lines.append(JournalLine(residual[0], "INR", residual[1], residual[1]))
    return Journal(number, "SETTLEMENT", day, f"SB{batch:08d}", tuple(lines))


def inr_settlement(
    number: int,
    batch: int,
    day: str,
    *,
    bank: tuple[str, str],
    fees: tuple[str, str],
    clearing: str,
    residual: tuple[str, str] | None = None,
) -> Journal:
    """The same for an INR batch, where every functional amount is the amount.

    ``fees`` is (`5100` amount, `1300` amount).
    """
    mdr, gst = fees
    return fx_settlement(
        number,
        batch,
        day,
        bank=bank,
        fx=("INR", INR_RATE, ""),
        mdr=(mdr, mdr),
        gst=(gst, gst),
        clearing=(clearing, clearing),
        residual=residual,
    )
