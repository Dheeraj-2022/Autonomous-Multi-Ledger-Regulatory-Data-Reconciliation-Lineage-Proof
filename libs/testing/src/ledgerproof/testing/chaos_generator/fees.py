"""Fee, tax and FX math for generated ledgers (I-1: exact Decimal, explicit rounding).

* MDR = round(gross x bps / 10^4); GST = round(MDR x gst_bps / 10^4); net = gross - MDR - GST.
* FX: round(amount x rate) in the target currency; the rate is a required argument, so a
  cross-currency conversion without a rate cannot be written.
* Every rounding goes through ``Money.rounded(policy)`` (ISO-4217 minor units), or through
  ``divide_round_half_even``, which rounds an exact rational and never a pre-rounded
  quotient.
"""

from __future__ import annotations

from decimal import Decimal, localcontext

from ledgerproof.core.currency import Currency
from ledgerproof.core.money import MONEY_CONTEXT, Money, MoneyTypeError, RoundingPolicy

_BPS_PER_UNIT = 10_000


def bps_fraction(bps: int) -> Decimal:
    """``bps / 10^4`` as an exact Decimal; ``bps`` is an int in 0..10000."""
    given: object = bps
    if isinstance(given, bool) or not isinstance(given, int):
        msg = f"bps must be an int, got {type(given).__name__}"
        raise TypeError(msg)
    if not 0 <= bps <= _BPS_PER_UNIT:
        msg = f"bps must be within 0..{_BPS_PER_UNIT}, got {bps}"
        raise ValueError(msg)
    return Decimal(f"{bps}e-4")  # the string constructor is exact


def mdr_fee(gross: Money, bps: int, policy: RoundingPolicy) -> Money:
    return gross.times(bps_fraction(bps)).rounded(policy)


def gst(mdr: Money, bps: int, policy: RoundingPolicy) -> Money:
    return mdr.times(bps_fraction(bps)).rounded(policy)


def net(gross: Money, mdr: Money, gst_amount: Money) -> Money:
    return gross - mdr - gst_amount


def convert(amount: Money, rate: Decimal, to: Currency, policy: RoundingPolicy) -> Money:
    """``amount x rate`` in ``to``, rounded once at ``to``'s minor units."""
    given: object = rate
    if not isinstance(given, Decimal):
        msg = f"rate must be a Decimal, got {type(given).__name__}"
        raise MoneyTypeError(msg)
    if not rate.is_finite() or rate <= 0:
        msg = f"rate must be a positive finite Decimal, got {rate}"
        raise ValueError(msg)
    if amount.currency == to:
        msg = f"convert {amount.currency.code} to the same currency: no conversion exists"
        raise ValueError(msg)
    return Money(amount.times(rate).amount, to).rounded(policy)


def apply_spread(rate: Decimal, spread_bps: int) -> Decimal:
    """The bank's rate after keeping ``spread_bps``: ``rate x (1 - bps / 10^4)``, exact."""
    with localcontext(MONEY_CONTEXT):  # traps Inexact/Rounded: exact or it raises
        return rate * (Decimal(1) - bps_fraction(spread_bps))


def divide_round_half_even(numerator: Decimal, denominator: Decimal, places: int) -> Decimal:
    """``numerator / denominator`` rounded half-even to ``places`` decimals, exactly.

    Works on the exact rational (integer arithmetic), so there is no intermediate rounding
    and no double rounding, whatever the ambient Decimal context.
    """
    if places < 0:
        msg = f"places must be >= 0, got {places}"
        raise ValueError(msg)
    if not (numerator.is_finite() and denominator.is_finite()):
        msg = "numerator and denominator must be finite"
        raise ValueError(msg)
    if denominator == 0:
        msg = "division by zero"
        raise ZeroDivisionError(msg)
    n_num, n_den = numerator.as_integer_ratio()
    d_num, d_den = denominator.as_integer_ratio()
    top = n_num * d_den * 10**places
    bottom = n_den * d_num
    negative = (top < 0) != (bottom < 0)
    quotient, remainder = divmod(abs(top), abs(bottom))
    twice = 2 * remainder
    if twice > abs(bottom) or (twice == abs(bottom) and quotient % 2 == 1):
        quotient += 1
    signed = -quotient if negative else quotient
    return Decimal(f"{signed}e-{places}")  # exact, independent of the context


def _ratio(fraction: Decimal) -> tuple[int, int]:
    if not fraction.is_finite():
        msg = f"fraction must be finite, got {fraction}"
        raise ValueError(msg)
    return fraction.as_integer_ratio()


def fraction_of(fraction: Decimal, whole: int) -> int:
    """``fraction * whole`` rounded half-even to an integer, on the exact rational.

    ``fraction * whole`` in the ambient context (28 digits by default) would round a long
    fraction *before* the half-even step, e.g. 0.4999...9 (31 digits) x 3 -> 1.5 -> 2.
    """
    numerator, denominator = _ratio(fraction)
    return int(divide_round_half_even(Decimal(numerator * whole), Decimal(denominator), 0))


def floor_fraction_of(fraction: Decimal, whole: int) -> int:
    """``floor(fraction * whole)`` on the exact rational: an explicit cap, never rounded up."""
    numerator, denominator = _ratio(fraction)
    return (numerator * whole) // denominator
