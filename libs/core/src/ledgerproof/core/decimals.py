"""Canonical string form of a Decimal, the input to hashing (ADR-0003).

Value-based: ``Decimal("1.10")`` and ``Decimal("1.1")`` are the same number and must hash
the same. The form is plain notation (never an exponent), no trailing fractional zeros,
and ``-0`` is ``0``.
"""

from __future__ import annotations

import decimal
from decimal import MAX_EMAX, MIN_EMIN, Context, Decimal
from typing import Final

__all__ = ["MAX_DECIMAL_EXPONENT", "canonical_decimal_str"]

MAX_DECIMAL_EXPONENT: Final = 1000
"""Plain notation is refused beyond 10**±1000 (ADR-0003 amendment 2026-12-19).

No ledger value comes near it (NUMERIC(38,10) spans 10**-10..10**28). Without the bound, a
hostile cell such as ``1E+999999999`` would expand into a gigabyte-long string."""

_EXACT_TRAPS: Final = [
    decimal.InvalidOperation,
    decimal.Inexact,
    decimal.Rounded,
    decimal.Subnormal,
    decimal.Underflow,
    decimal.Overflow,
]


def canonical_decimal_str(value: Decimal) -> str:
    """Return the canonical plain-notation string for a finite Decimal."""
    given: object = value  # runtime guard: callers at boundaries may be untyped
    if not isinstance(given, Decimal):
        msg = f"expected Decimal, got {type(given).__name__}"
        raise TypeError(msg)
    if not value.is_finite():
        msg = f"only finite Decimals have a canonical form, got {value}"
        raise ValueError(msg)
    if value.is_zero():
        return "0"
    # Precision == the value's own digit count and unbounded exponents, so normalize()
    # strips trailing zeros without rounding a digit or underflowing to zero (the default
    # Emin turned 1E-1000000 into "0", a hash collision with zero). Any rounding traps.
    exact = Context(
        prec=len(value.as_tuple().digits), Emin=MIN_EMIN, Emax=MAX_EMAX, traps=_EXACT_TRAPS
    )
    normal = value.normalize(exact)
    exponent = int(normal.as_tuple().exponent)
    if exponent < -MAX_DECIMAL_EXPONENT or normal.adjusted() > MAX_DECIMAL_EXPONENT:
        msg = f"Decimal exponent beyond 10**±{MAX_DECIMAL_EXPONENT} has no canonical form: {value}"
        raise ValueError(msg)
    return format(normal, "f")
