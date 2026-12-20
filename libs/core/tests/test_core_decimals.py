"""canonical_decimal_str: one value-based string per Decimal value (hash input, ADR-0003)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerproof.core.canonical import CanonicalizationError, canonical_bytes
from ledgerproof.core.decimals import canonical_decimal_str


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1.10", "1.1"),
        ("1.1", "1.1"),
        ("1E+2", "100"),
        ("100", "100"),
        ("-0", "0"),
        ("0.000", "0"),
        ("-0.00", "0"),
        ("0.000001", "0.000001"),
        ("1E-10", "0.0000000001"),
        ("-12.3400", "-12.34"),
        ("12345678901234567890123456789012345678", "12345678901234567890123456789012345678"),
        ("1234567890123456789012345678.1234567890", "1234567890123456789012345678.123456789"),
    ],
)
def test_canonical_decimal_examples(value: str, expected: str) -> None:
    assert canonical_decimal_str(Decimal(value)) == expected


@given(st.decimals(allow_nan=False, allow_infinity=False))
def test_canonical_decimal_roundtrips_by_value(value: Decimal) -> None:
    text = canonical_decimal_str(value)
    assert Decimal(text) == value
    assert "E" not in text
    assert "e" not in text
    assert canonical_decimal_str(Decimal(text)) == text


@pytest.mark.parametrize("value", ["NaN", "sNaN", "Infinity", "-Infinity"])
def test_canonical_decimal_rejects_non_finite(value: str) -> None:
    with pytest.raises(ValueError, match="finite"):
        canonical_decimal_str(Decimal(value))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1E-1000", "0." + "0" * 999 + "1"),
        ("1E+1000", "1" + "0" * 1000),
        ("-5E-1000", "-0." + "0" * 999 + "5"),
        ("100E-1002", "0." + "0" * 999 + "1"),
    ],
)
def test_canonical_decimal_exact_at_the_exponent_bound(value: str, expected: str) -> None:
    assert canonical_decimal_str(Decimal(value)) == expected


@pytest.mark.parametrize(
    "value", ["1E-1001", "1E+1001", "1E-1000000", "-1E-1000000", "1E+1000000", "1E-999999999"]
)
def test_canonical_decimal_rejects_beyond_the_exponent_bound(value: str) -> None:
    """Regression (A11 review): 1E-1000000 underflowed to "0" and hashed like zero."""
    with pytest.raises(ValueError, match="exponent"):
        canonical_decimal_str(Decimal(value))


def test_canonical_bytes_never_collides_a_tiny_value_with_zero() -> None:
    with pytest.raises(CanonicalizationError, match="exponent"):
        canonical_bytes(Decimal("1E-1000000"))
    assert canonical_bytes(Decimal("1E-1000")) != canonical_bytes(Decimal(0))


@pytest.mark.parametrize("value", [1, "1", True])
def test_canonical_decimal_rejects_non_decimal(value: object) -> None:
    with pytest.raises(TypeError):
        canonical_decimal_str(value)  # type: ignore[arg-type]
