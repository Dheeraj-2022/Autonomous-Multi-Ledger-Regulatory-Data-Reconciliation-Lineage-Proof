"""Exact money strings (I-1). Strict coverage path.

Parquet ``decimal128(38,10)`` arrives as ``Decimal`` with ten fractional digits. It is shown at
the currency's ISO-4217 minor units only when that drops nothing but zeros; otherwise every
significant digit is kept. Nothing is ever rounded.
"""

from __future__ import annotations

from decimal import Decimal

from ledgerproof.api.models.common import Money
from ledgerproof.core.currency import get_currency
from ledgerproof.core.decimals import canonical_decimal_str


def exact_amount(value: Decimal, currency: str) -> str:
    """Plain-notation string of ``value``, padded to the currency's minor units if shorter."""
    given: object = value
    if not isinstance(given, Decimal):
        msg = f"money must be Decimal, got {type(given).__name__}"
        raise TypeError(msg)
    minor = get_currency(currency).minor_units
    text = canonical_decimal_str(value)  # exact, trailing zeros stripped, raises if not finite
    whole, _, frac = text.partition(".")
    if len(frac) >= minor:
        return text
    padded = frac.ljust(minor, "0")
    return f"{whole}.{padded}" if padded else whole


def money_or_none(value: Decimal | None, currency: str | None) -> Money | None:
    """``Money`` when both parts are present, ``None`` when both are absent."""
    if value is None and currency is None:
        return None
    if value is None or currency is None:
        msg = "an amount and its currency must be both present or both null"
        raise ValueError(msg)
    return Money(amount=exact_amount(value, currency), currency=currency)
