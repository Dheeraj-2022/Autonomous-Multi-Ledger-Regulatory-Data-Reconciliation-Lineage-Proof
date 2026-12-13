"""Canonical string form of a Decimal, the input to hashing (ADR-0003).

Value-based: ``Decimal("1.10")`` and ``Decimal("1.1")`` are the same number and must hash
the same. The form is plain notation (never an exponent), no trailing fractional zeros,
and ``-0`` is ``0``.
"""

from __future__ import annotations

from decimal import Context, Decimal

__all__ = ["canonical_decimal_str"]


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
    # Precision == the value's own digit count, so normalize() strips trailing zeros
    # without ever rounding a significant digit.
    exact = Context(prec=len(value.as_tuple().digits))
    return format(value.normalize(exact), "f")
