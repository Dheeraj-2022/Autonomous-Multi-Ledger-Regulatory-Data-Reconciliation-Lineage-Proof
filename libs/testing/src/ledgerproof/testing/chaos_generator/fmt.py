"""Text forms of values in ledger files (docs/contracts/ledger-files.v1.md section 1).

Every formatter is exact: a value that would need rounding to fit raises instead.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from ledgerproof.core.money import HALF_EVEN, Money
from ledgerproof.testing.chaos_generator.fees import divide_round_half_even


def amount(money: Money) -> str:
    """``-1234.50``: exactly the currency's minor-unit decimals, never ``-0.00``."""
    if not money.is_minor_exact():
        msg = f"{money!r} has more decimals than {money.currency.code} allows"
        raise ValueError(msg)
    value = money.rounded(HALF_EVEN).amount  # exact here: only fixes the exponent
    if value.is_zero():
        value = value.copy_abs()
    return f"{value:f}"


def mt940_amount(money: Money) -> str:
    """``1234,50``: MT940 amounts are unsigned, with a comma decimal separator."""
    if money.amount < 0:
        msg = f"MT940 amounts are unsigned; got {money!r}"
        raise ValueError(msg)
    return amount(money).replace(".", ",")


def fixed(value: Decimal, places: int) -> str:
    """``value`` with exactly ``places`` decimals; raises if that would round it."""
    quantized = divide_round_half_even(value, Decimal(1), places)
    if quantized != value:
        msg = f"{value} does not fit {places} decimals"
        raise ValueError(msg)
    return f"{quantized:f}"


def optional_fixed(value: Decimal | None, places: int) -> str:
    return "" if value is None else fixed(value, places)


def optional_amount(money: Money | None) -> str:
    return "" if money is None else amount(money)


def utc_timestamp(moment: datetime) -> str:
    """``2026-01-01T18:30:00Z``: whole seconds, UTC."""
    if moment.utcoffset() != timedelta(0) or moment.microsecond:
        msg = f"expected a whole-second UTC datetime, got {moment!r}"
        raise ValueError(msg)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def optional_date(value: date | None) -> str:
    return "" if value is None else value.isoformat()
