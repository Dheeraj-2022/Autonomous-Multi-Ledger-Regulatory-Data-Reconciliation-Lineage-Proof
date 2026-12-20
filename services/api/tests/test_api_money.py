"""Exact money strings (I-1): never rounded, never a float."""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerproof.api.models.common import Money
from ledgerproof.api.readers.money import exact_amount, money_or_none


@pytest.mark.parametrize(
    ("value", "currency", "expected"),
    [
        (Decimal("1234.5000000000"), "INR", "1234.50"),
        (Decimal("1234.0000000000"), "JPY", "1234"),
        (Decimal("12.3450000000"), "KWD", "12.345"),
        (Decimal("-425565.2200000000"), "USD", "-425565.22"),
        (Decimal("0.0000000000"), "INR", "0.00"),
        (Decimal("0.0000000000"), "JPY", "0"),
        (Decimal("1.2345678901"), "INR", "1.2345678901"),
        (Decimal("7.5000000000"), "JPY", "7.5"),
        (Decimal("1E+3"), "USD", "1000.00"),
    ],
)
def test_api_money_exact_amount(value: Decimal, currency: str, expected: str) -> None:
    assert exact_amount(value, currency) == expected


@given(
    units=st.integers(min_value=-(10**38) + 1, max_value=10**38 - 1),
    currency=st.sampled_from(["INR", "USD", "EUR", "AED", "JPY", "KWD", "BHD"]),
)
def test_api_money_round_trip_is_exact(units: int, currency: str) -> None:
    value = Decimal(units).scaleb(-10)  # every decimal128(38,10) value
    assert Decimal(exact_amount(value, currency)) == value


@pytest.mark.parametrize("bad", [1, True, "1.00"])
def test_api_money_rejects_non_decimal(bad: object) -> None:
    with pytest.raises(TypeError):
        exact_amount(bad, "INR")  # type: ignore[arg-type]


def test_api_money_rejects_float() -> None:
    value: object = 0.1  # nosemgrep: lp-float-ban -- the test proves float is refused
    with pytest.raises(TypeError):
        exact_amount(value, "INR")  # type: ignore[arg-type]


def test_api_money_rejects_non_finite() -> None:
    with pytest.raises(ValueError, match="finite"):
        exact_amount(Decimal("NaN"), "INR")


def test_api_money_or_none() -> None:
    assert money_or_none(None, None) is None
    assert money_or_none(Decimal("5.0000000000"), "INR") == Money(amount="5.00", currency="INR")
    with pytest.raises(ValueError, match="both"):
        money_or_none(Decimal(1), None)
    with pytest.raises(ValueError, match="both"):
        money_or_none(None, "INR")
