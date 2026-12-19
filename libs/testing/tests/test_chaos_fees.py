"""Fee, tax and FX math: exact Decimal, explicit ROUND_HALF_EVEN at ISO-4217 minor units."""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Context, Decimal, localcontext

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerproof.core.currency import get_currency
from ledgerproof.core.money import HALF_EVEN, Money, MoneyTypeError, RoundingPolicy
from ledgerproof.testing.chaos_generator import fees

INR = get_currency("INR")
USD = get_currency("USD")


def inr(amount: str) -> Money:
    return Money.of(amount, "INR")


def test_mdr_and_gst_on_one_thousand_rupees_at_180_bps() -> None:
    mdr = fees.mdr_fee(inr("1000.00"), 180, HALF_EVEN)
    assert mdr == inr("18.00")
    assert fees.gst(mdr, 1800, HALF_EVEN) == inr("3.24")
    assert fees.net(inr("1000.00"), mdr, inr("3.24")) == inr("978.76")


@pytest.mark.parametrize(
    ("gross", "bps", "expected"),
    [
        ("7.00", 150, "0.10"),  # 0.105 -> even 0.10 (half-up would give 0.11)
        ("9.00", 150, "0.14"),  # 0.135 -> even 0.14
        ("1.00", 50, "0.00"),  # 0.005 -> even 0.00
        ("3.00", 50, "0.02"),  # 0.015 -> even 0.02
    ],
)
def test_mdr_ties_round_half_even(gross: str, bps: int, expected: str) -> None:
    assert fees.mdr_fee(inr(gross), bps, HALF_EVEN) == inr(expected)


@pytest.mark.parametrize(("mdr", "expected"), [("0.25", "0.04"), ("0.75", "0.14")])
def test_gst_ties_round_half_even(mdr: str, expected: str) -> None:
    # 0.045 -> 0.04 and 0.135 -> 0.14 at 18 %.
    assert fees.gst(inr(mdr), 1800, HALF_EVEN) == inr(expected)


def test_policy_is_honoured_not_assumed() -> None:
    half_up = RoundingPolicy(default_mode=ROUND_HALF_UP)
    assert fees.mdr_fee(inr("7.00"), 150, half_up) == inr("0.11")


def test_fees_respect_the_currency_minor_units() -> None:
    assert fees.mdr_fee(Money.of("1001", "JPY"), 150, HALF_EVEN) == Money.of("15", "JPY")
    assert fees.mdr_fee(Money.of("10.000", "KWD"), 155, HALF_EVEN) == Money.of("0.155", "KWD")


@pytest.mark.parametrize("bps", [-1, 10001])
def test_bps_out_of_range_is_rejected(bps: int) -> None:
    with pytest.raises(ValueError, match="bps"):
        fees.mdr_fee(inr("1.00"), bps, HALF_EVEN)


@pytest.mark.parametrize("bps", [True, "150", Decimal(150)])
def test_bps_must_be_a_plain_int(bps: object) -> None:
    with pytest.raises(TypeError, match="bps"):
        fees.gst(inr("1.00"), bps, HALF_EVEN)  # type: ignore[arg-type]


def test_bps_fraction_is_exact() -> None:
    assert fees.bps_fraction(1800) == Decimal("0.1800")
    assert fees.bps_fraction(0) == Decimal(0)


def test_convert_multiplies_then_rounds_in_the_target_currency() -> None:
    assert fees.convert(Money.of("100.00", "USD"), Decimal("83.250000"), INR, HALF_EVEN) == inr(
        "8325.00"
    )
    # 12.34 x 83.251234 = 1027.32022756 -> 1027.32
    assert fees.convert(Money.of("12.34", "USD"), Decimal("83.251234"), INR, HALF_EVEN) == inr(
        "1027.32"
    )
    # 0.01 USD x 0.5 = 0.005 INR -> ties to even 0.00
    assert fees.convert(Money.of("0.01", "USD"), Decimal("0.5"), INR, HALF_EVEN) == inr("0.00")


def test_convert_needs_a_rate() -> None:
    with pytest.raises(TypeError):
        fees.convert(Money.of("1.00", "USD"), to=INR, policy=HALF_EVEN)  # type: ignore[call-arg]


def test_convert_refuses_same_currency() -> None:
    with pytest.raises(ValueError, match="same currency"):
        fees.convert(inr("1.00"), Decimal(1), INR, HALF_EVEN)


@pytest.mark.parametrize("rate", [Decimal(0), Decimal(-1), Decimal("NaN"), Decimal("Infinity")])
def test_convert_refuses_non_positive_or_non_finite_rates(rate: Decimal) -> None:
    with pytest.raises(ValueError, match="rate"):
        fees.convert(Money.of("1.00", "USD"), rate, INR, HALF_EVEN)


@pytest.mark.parametrize("rate", [83.25, "83.25", 83])
def test_convert_refuses_non_decimal_rates(rate: object) -> None:
    with pytest.raises(MoneyTypeError, match="Decimal"):
        fees.convert(Money.of("1.00", "USD"), rate, INR, HALF_EVEN)  # type: ignore[arg-type]


def test_apply_spread_is_exact() -> None:
    assert fees.apply_spread(Decimal("83.250000"), 15) == Decimal("83.12512500")
    assert fees.apply_spread(Decimal("83.250000"), 0) == Decimal("83.250000")


def test_apply_spread_validates_bps() -> None:
    with pytest.raises(ValueError, match="bps"):
        fees.apply_spread(Decimal("83.25"), 10001)


@pytest.mark.parametrize(
    ("numerator", "denominator", "places", "expected"),
    [
        ("1", "8", 2, "0.12"),  # 0.125 -> even
        ("3", "8", 2, "0.38"),  # 0.375 -> even
        ("-1", "8", 2, "-0.12"),
        ("1", "-8", 2, "-0.12"),
        ("-3", "-8", 2, "0.38"),
        ("83.250000", "3.6725", 6, "22.668482"),
        ("10", "4", 0, "2"),  # 2.5 -> even 2
        ("7", "2", 0, "4"),  # 3.5 -> even 4
        ("0", "3", 4, "0.0000"),
        ("2", "3", 4, "0.6667"),
    ],
)
def test_divide_round_half_even_is_exact(
    numerator: str, denominator: str, places: int, expected: str
) -> None:
    result = fees.divide_round_half_even(Decimal(numerator), Decimal(denominator), places)
    assert result == Decimal(expected)
    assert result.as_tuple().exponent == -places


def test_divide_round_half_even_rejects_bad_input() -> None:
    with pytest.raises(ZeroDivisionError):
        fees.divide_round_half_even(Decimal(1), Decimal(0), 2)
    with pytest.raises(ValueError, match="places"):
        fees.divide_round_half_even(Decimal(1), Decimal(3), -1)
    with pytest.raises(ValueError, match="finite"):
        fees.divide_round_half_even(Decimal("NaN"), Decimal(3), 2)


_AMOUNTS = st.decimals(
    min_value=Decimal("0.01"), max_value=Decimal("10000000.00"), places=2, allow_nan=False
)


@given(gross=_AMOUNTS, bps=st.integers(min_value=0, max_value=10000))
def test_fee_math_matches_a_high_precision_reference(gross: Decimal, bps: int) -> None:
    money = inr(str(gross))
    mdr = fees.mdr_fee(money, bps, HALF_EVEN)
    gst = fees.gst(mdr, 1800, HALF_EVEN)
    with localcontext(Context(prec=60)):
        ref_mdr = (gross * bps / 10000).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
        ref_gst = (ref_mdr * Decimal("0.18")).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
    assert mdr == inr(str(ref_mdr))
    assert gst == inr(str(ref_gst))
    assert fees.net(money, mdr, gst) + mdr + gst == money


@given(
    numerator=st.integers(min_value=-(10**12), max_value=10**12),
    denominator=st.integers(min_value=1, max_value=10**6),
    places=st.integers(min_value=0, max_value=8),
)
def test_divide_round_half_even_matches_a_high_precision_reference(
    numerator: int, denominator: int, places: int
) -> None:
    result = fees.divide_round_half_even(Decimal(numerator), Decimal(denominator), places)
    with localcontext(Context(prec=80)):
        ref = (Decimal(numerator) / Decimal(denominator)).quantize(
            Decimal(1).scaleb(-places), rounding=ROUND_HALF_EVEN
        )
    assert result == ref


# 31 significant digits: in Python's default 28-digit context, ``x * 3`` rounds up to
# 1.5000000000000000000000000000 (then half-even -> 2) and ``y * 4`` up to 1 (A11 review).
JUST_BELOW_HALF = Decimal("0.4999999999999999999999999999999")
JUST_BELOW_QUARTER = Decimal("0.2499999999999999999999999999999")


@pytest.mark.parametrize(
    ("fraction", "whole", "expected"),
    [
        (Decimal("0.005"), 100_000, 500),
        (Decimal("0.005"), 500, 2),  # 2.5 -> even 2
        (Decimal("0.005"), 700, 4),  # 3.5 -> even 4
        (Decimal(0), 9, 0),
        (Decimal(1), 9, 9),
        (JUST_BELOW_HALF, 3, 1),
        (Decimal("0.5000000000000000000000000000001"), 3, 2),
    ],
)
def test_fraction_of_rounds_half_even_exactly(fraction: Decimal, whole: int, expected: int) -> None:
    assert fees.fraction_of(fraction, whole) == expected


@pytest.mark.parametrize(
    ("fraction", "whole", "expected"),
    [
        (Decimal("0.25"), 347, 86),  # 86.75 -> 86
        (Decimal("0.25"), 4, 1),
        (JUST_BELOW_QUARTER, 4, 0),
        (Decimal(0), 9, 0),
    ],
)
def test_floor_fraction_of_floors_exactly(fraction: Decimal, whole: int, expected: int) -> None:
    assert fees.floor_fraction_of(fraction, whole) == expected


def test_fraction_helpers_reject_non_finite() -> None:
    with pytest.raises(ValueError, match="finite"):
        fees.fraction_of(Decimal("NaN"), 3)
    with pytest.raises(ValueError, match="finite"):
        fees.floor_fraction_of(Decimal("Infinity"), 3)
