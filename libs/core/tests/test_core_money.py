"""Money: Decimal + ISO-4217, refuses float, refuses cross-currency, never rounds implicitly."""

from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Context, Decimal, localcontext

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerproof.core.currency import get_currency
from ledgerproof.core.decimals import canonical_decimal_str
from ledgerproof.core.money import (
    HALF_EVEN,
    CurrencyMismatchError,
    InvalidAmountError,
    Money,
    MoneyPrecisionError,
    MoneyTypeError,
    RoundingPolicy,
)

CODES = ("INR", "USD", "EUR", "AED", "JPY", "KWD", "BHD")

# DECIMAL(38,10)-shaped amounts: <= 28 integer digits, 0..10 decimal places, built from
# strings so construction itself is exact (no context rounding).
amounts = st.builds(
    lambda units, places: Decimal(f"{units}E-{places}"),
    st.integers(min_value=-(10**38) + 1, max_value=10**38 - 1),
    st.integers(min_value=0, max_value=10),
)
codes = st.sampled_from(CODES)


def money(amount: Decimal, code: str = "INR") -> Money:
    return Money.of(amount, code)


# ------------------------------------------------------------------ construction


@pytest.mark.parametrize("amount", [Decimal("12.50"), 12, "12.50", "-0.0001", "1E+3"])
def test_of_accepts_decimal_int_and_str(amount: Decimal | int | str) -> None:
    m = Money.of(amount, "INR")
    assert m.amount == Decimal(str(amount))
    assert m.currency == get_currency("INR")


def test_of_accepts_currency_instance() -> None:
    usd = get_currency("USD")
    assert Money.of(1, usd).currency is usd


@given(st.floats(allow_nan=True, allow_infinity=True))
def test_money_rejects_any_float(value: float) -> None:
    with pytest.raises(MoneyTypeError, match="float"):
        Money.of(value, "INR")  # type: ignore[arg-type]
    with pytest.raises(MoneyTypeError, match="float"):
        Money.of(1, "INR").times(value)  # type: ignore[arg-type]
    with pytest.raises(MoneyTypeError):
        Money.of(1, "INR") + value  # type: ignore[operator]


@pytest.mark.parametrize("value", [True, False, None, b"1", [1], object()])
def test_of_rejects_non_amount_types(value: object) -> None:
    with pytest.raises(MoneyTypeError):
        Money.of(value, "INR")  # type: ignore[arg-type]


@pytest.mark.parametrize("value", ["NaN", "sNaN", "Infinity", "-Infinity", "abc", "1,5", ""])
def test_of_rejects_non_finite_or_unparsable(value: str) -> None:
    with pytest.raises(InvalidAmountError):
        Money.of(value, "INR")
    if value in {"NaN", "Infinity", "-Infinity"}:
        with pytest.raises(InvalidAmountError):
            Money.of(Decimal(value), "INR")


def test_direct_construction_is_validated() -> None:
    with pytest.raises(MoneyTypeError):
        Money(1, get_currency("INR"))  # type: ignore[arg-type]
    with pytest.raises(MoneyTypeError):
        Money(Decimal(1), "INR")  # type: ignore[arg-type]
    with pytest.raises(InvalidAmountError):
        Money(Decimal("NaN"), get_currency("INR"))


def test_of_rejects_bad_currency() -> None:
    with pytest.raises(MoneyTypeError):
        Money.of(1, 356)  # type: ignore[arg-type]


def test_money_is_immutable() -> None:
    m = money(Decimal(1))
    with pytest.raises(AttributeError):
        m.amount = Decimal(2)  # type: ignore[misc]


# ------------------------------------------------------------------ arithmetic laws


@given(amounts, amounts, amounts, codes)
def test_money_add_associative(a: Decimal, b: Decimal, c: Decimal, code: str) -> None:
    x, y, z = money(a, code), money(b, code), money(c, code)
    assert (x + y) + z == x + (y + z)


@given(amounts, amounts, codes)
def test_money_add_commutative(a: Decimal, b: Decimal, code: str) -> None:
    assert money(a, code) + money(b, code) == money(b, code) + money(a, code)


@given(amounts, codes)
def test_money_zero_identity_and_neg_inverse(a: Decimal, code: str) -> None:
    x = money(a, code)
    zero = Money.zero(code)
    assert x + zero == x
    assert x + (-x) == zero
    assert x - x == zero
    assert abs(-x) == abs(x)
    assert abs(x).amount >= 0


@given(amounts, amounts, st.integers(-(10**18), 10**18), st.integers(0, 18))
def test_money_arithmetic_is_exact_vs_unbounded(
    a: Decimal, b: Decimal, factor_units: int, factor_places: int
) -> None:
    factor = Decimal(f"{factor_units}E-{factor_places}")
    with localcontext(Context(prec=200)):
        expected_sum, expected_diff = a + b, a - b
        expected_product, expected_times_7 = a * factor, a * 7
        expected_neg, expected_abs = -a, abs(a)
    assert (money(a) + money(b)).amount == expected_sum
    assert (money(a) - money(b)).amount == expected_diff
    assert money(a).times(factor).amount == expected_product
    assert money(a).times(7).amount == expected_times_7
    assert (-money(a)).amount == expected_neg
    assert abs(money(a)).amount == expected_abs


def test_negation_is_exact_beyond_default_context_precision() -> None:
    """Regression: unary minus used to round 29+ digit amounts to the ambient prec=28."""
    x = Money.of(Decimal("10000000000000000000000000001"), "INR")
    assert (-x).amount == Decimal("-10000000000000000000000000001")
    assert x + (-x) == Money.zero("INR")
    assert abs(-x) == x


def test_arithmetic_that_would_round_raises_instead() -> None:
    huge = Money.of(Decimal("9" * 76), "INR")
    with pytest.raises(MoneyPrecisionError):
        huge + Money.of(Decimal("0.1"), "INR")
    with pytest.raises(MoneyPrecisionError):
        huge.times(Decimal("1.1"))


@given(codes, codes)
def test_money_cross_currency_rejected(c1: str, c2: str) -> None:
    if c1 == c2:
        return
    x, y = Money.of(1, c1), Money.of(1, c2)
    with pytest.raises(CurrencyMismatchError):
        x + y
    with pytest.raises(CurrencyMismatchError):
        x - y
    for op in (x.__lt__, x.__le__, x.__gt__, x.__ge__):
        with pytest.raises(CurrencyMismatchError):
            op(y)
    assert x != y


def test_ordering_within_currency() -> None:
    one, two = Money.of(1, "INR"), Money.of(2, "INR")
    assert one < two
    assert one <= two
    assert two > one
    assert two >= one
    assert one <= Money.of("1.00", "INR")


@pytest.mark.parametrize("other", [1, Decimal(1), "1"])
def test_ordering_and_arithmetic_reject_non_money(other: object) -> None:
    m = Money.of(1, "INR")
    with pytest.raises(MoneyTypeError):
        _ = m < other  # type: ignore[operator]
    with pytest.raises(MoneyTypeError):
        m - other  # type: ignore[operator]


@pytest.mark.parametrize("factor", [True, "2", Money.of(2, "INR"), None])
def test_times_rejects_non_numeric_factor(factor: object) -> None:
    with pytest.raises(MoneyTypeError):
        Money.of(1, "INR").times(factor)  # type: ignore[arg-type]


def test_times_rejects_non_finite_factor() -> None:
    with pytest.raises(InvalidAmountError):
        Money.of(1, "INR").times(Decimal("Infinity"))


def test_total_sums_same_currency_and_handles_empty() -> None:
    items = [Money.of("1.10", "INR"), Money.of("2.20", "INR"), Money.of("-0.30", "INR")]
    assert Money.total(items, "INR") == Money.of("3.00", "INR")
    assert Money.total([], "INR") == Money.zero("INR")
    with pytest.raises(CurrencyMismatchError):
        Money.total([Money.of(1, "USD")], "INR")


def test_equal_values_with_different_exponents_are_equal_and_hash_equal() -> None:
    a, b = Money.of("1.10", "INR"), Money.of("1.1", "INR")
    assert a == b
    assert hash(a) == hash(b)


# ------------------------------------------------------------------ explicit rounding


@pytest.mark.parametrize(
    ("code", "amount", "expected"),
    [
        ("INR", "2.345", "2.34"),
        ("INR", "2.355", "2.36"),
        ("INR", "-2.345", "-2.34"),
        ("INR", "2.3450000001", "2.35"),
        ("JPY", "2.5", "2"),
        ("JPY", "3.5", "4"),
        ("KWD", "1.2345", "1.234"),
        ("KWD", "1.2355", "1.236"),
        ("BHD", "0.0005", "0.000"),
    ],
)
def test_rounded_half_even_at_iso_minor_units(code: str, amount: str, expected: str) -> None:
    result = Money.of(amount, code).rounded(HALF_EVEN)
    assert result == Money.of(expected, code)
    assert result.amount.as_tuple().exponent == -get_currency(code).minor_units


def test_rounded_requires_an_explicit_policy() -> None:
    with pytest.raises(TypeError):
        Money.of("2.345", "INR").rounded()  # type: ignore[call-arg]


def test_rounding_policy_overrides_per_currency() -> None:
    policy = RoundingPolicy(overrides=(("JPY", ROUND_DOWN),))
    assert Money.of("3.9", "JPY").rounded(policy) == Money.of(3, "JPY")
    assert Money.of("2.345", "INR").rounded(policy) == Money.of("2.34", "INR")
    assert policy.mode_for(get_currency("INR")) == ROUND_HALF_EVEN


def test_rounding_policy_rejects_unknown_modes() -> None:
    with pytest.raises(ValueError, match="rounding mode"):
        RoundingPolicy(default_mode="ROUND_SOMETIMES")
    with pytest.raises(ValueError, match="rounding mode"):
        RoundingPolicy(overrides=(("INR", "nope"),))
    assert RoundingPolicy(default_mode=ROUND_HALF_UP).mode_for(get_currency("INR")) == ROUND_HALF_UP


@pytest.mark.parametrize(
    ("code", "amount", "exact"),
    [
        ("INR", "1.23", True),
        ("INR", "1.230", True),
        ("INR", "1.235", False),
        ("JPY", "5", True),
        ("JPY", "5.1", False),
        ("KWD", "0.001", True),
        ("INR", "1E+5", True),
    ],
)
def test_is_minor_exact(code: str, amount: str, exact: bool) -> None:
    assert Money.of(amount, code).is_minor_exact() is exact


# ------------------------------------------------------------------ canonical form


@given(amounts, codes)
def test_money_canonical_roundtrip(a: Decimal, code: str) -> None:
    m = money(a, code)
    data = m.to_canonical()
    assert data == {"amount": canonical_decimal_str(a), "currency": code}
    assert Money.from_canonical(data) == m


def test_canonical_form_is_value_based() -> None:
    assert Money.of("1.10", "INR").to_canonical() == Money.of("1.1", "INR").to_canonical()


@pytest.mark.parametrize(
    "data",
    [
        {"amount": "1", "currency": "INR", "extra": "x"},
        {"amount": 1, "currency": "INR"},
        {"amount": "1"},
        {"amount": "1", "currency": 356},
    ],
)
def test_from_canonical_is_strict(data: dict[str, object]) -> None:
    with pytest.raises((MoneyTypeError, InvalidAmountError)):
        Money.from_canonical(data)


def test_repr_is_unambiguous() -> None:
    assert repr(Money.of("12.50", "INR")) == "Money('12.50', 'INR')"
