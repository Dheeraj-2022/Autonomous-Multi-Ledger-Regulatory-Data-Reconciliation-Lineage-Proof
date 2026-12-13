"""``Money``: an exact Decimal amount in an ISO-4217 currency (CLAUDE.md I-1, section 2).

Laws enforced here:

* No ``float``, ever. ``bool`` is not a number either.
* No cross-currency arithmetic or ordering (``CurrencyMismatchError``).
* No implicit rounding: arithmetic runs in ``MONEY_CONTEXT``, which traps ``Inexact`` and
  ``Rounded``, so a result that cannot be represented exactly raises
  ``MoneyPrecisionError``. The only rounding is ``Money.rounded(policy)``, which takes an
  explicit ``RoundingPolicy`` and rounds to the currency's ISO-4217 minor units.
"""

from __future__ import annotations

import decimal
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import (
    ROUND_05UP,
    ROUND_CEILING,
    ROUND_DOWN,
    ROUND_FLOOR,
    ROUND_HALF_DOWN,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    ROUND_UP,
    Context,
    Decimal,
    localcontext,
)
from typing import Final

from ledgerproof.core.currency import Currency, get_currency
from ledgerproof.core.decimals import canonical_decimal_str

__all__ = [
    "HALF_EVEN",
    "MONEY_CONTEXT",
    "CurrencyMismatchError",
    "InvalidAmountError",
    "Money",
    "MoneyPrecisionError",
    "MoneyTypeError",
    "RoundingPolicy",
]

#: Exact arithmetic for DECIMAL(38,10)-sized operands (a product of two 38-digit values
#: fits in 76 digits). Any rounding at all raises.
MONEY_CONTEXT: Final = Context(
    prec=76,
    rounding=ROUND_HALF_EVEN,
    traps=[
        decimal.InvalidOperation,
        decimal.DivisionByZero,
        decimal.Overflow,
        decimal.Underflow,
        decimal.Inexact,
        decimal.Rounded,
    ],
)

_ROUNDING_MODES: Final = frozenset(
    {
        ROUND_05UP,
        ROUND_CEILING,
        ROUND_DOWN,
        ROUND_FLOOR,
        ROUND_HALF_DOWN,
        ROUND_HALF_EVEN,
        ROUND_HALF_UP,
        ROUND_UP,
    }
)


class MoneyTypeError(TypeError):
    """A non-Decimal (notably float or bool) or a non-Money operand reached Money."""


class CurrencyMismatchError(ValueError):
    """Arithmetic or ordering across two different currencies."""


class InvalidAmountError(ValueError):
    """The amount is not a finite decimal number."""


class MoneyPrecisionError(ArithmeticError):
    """The exact result would need rounding; Money never rounds implicitly."""


@dataclass(frozen=True, slots=True)
class RoundingPolicy:
    """Explicit rounding mode per currency (default ``ROUND_HALF_EVEN``)."""

    default_mode: str = ROUND_HALF_EVEN
    overrides: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        for mode in (self.default_mode, *(m for _, m in self.overrides)):
            if mode not in _ROUNDING_MODES:
                msg = f"unknown decimal rounding mode {mode!r}"
                raise ValueError(msg)

    def mode_for(self, currency: Currency) -> str:
        for code, mode in self.overrides:
            if code == currency.code:
                return mode
        return self.default_mode


HALF_EVEN: Final = RoundingPolicy()


def _float_message(value: object) -> str:
    return f"Money refuses {type(value).__name__} {value!r}: use Decimal, int or str"


def _to_decimal(value: object) -> Decimal:
    """Exact conversion of an accepted amount type; never via float."""
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise MoneyTypeError(_float_message(value))
    try:
        # The constructor is exact; the context only decides whether bad syntax raises.
        with localcontext(Context(traps=[decimal.InvalidOperation])):
            result = Decimal(value)
    except decimal.InvalidOperation:
        msg = f"not a decimal number: {value!r}"
        raise InvalidAmountError(msg) from None
    if not result.is_finite():
        msg = f"amount must be finite, got {value!r}"
        raise InvalidAmountError(msg)
    return result


@dataclass(frozen=True, slots=True)
class Money:
    """An exact amount in an ISO-4217 currency. Construct with ``Money.of(...)``."""

    amount: Decimal
    currency: Currency

    def __post_init__(self) -> None:
        # Runtime guards: callers at boundaries may be untyped, so re-check what the
        # annotations promise (via `object` locals, which keeps mypy's reachability honest).
        amount: object = self.amount
        currency: object = self.currency
        if not isinstance(amount, Decimal):
            raise MoneyTypeError(_float_message(amount))
        if not amount.is_finite():
            msg = f"amount must be finite, got {amount!r}"
            raise InvalidAmountError(msg)
        if not isinstance(currency, Currency):
            msg = f"currency must be a Currency, got {type(currency).__name__}"
            raise MoneyTypeError(msg)

    # ---------------------------------------------------------------- constructors

    @classmethod
    def of(cls, amount: Decimal | int | str, currency: str | Currency) -> Money:
        given: object = currency  # runtime guard (see __post_init__)
        if isinstance(given, str):
            resolved = get_currency(given)
        elif isinstance(given, Currency):
            resolved = given
        else:
            msg = f"currency must be an ISO-4217 code or Currency, got {currency!r}"
            raise MoneyTypeError(msg)
        return cls(_to_decimal(amount), resolved)

    @classmethod
    def zero(cls, currency: str | Currency) -> Money:
        return cls.of(0, currency)

    @classmethod
    def total(cls, items: Iterable[Money], currency: str | Currency) -> Money:
        """Exact sum of ``items``, all of which must be in ``currency`` (empty -> zero)."""
        result = cls.zero(currency)
        for item in items:
            result = result + item
        return result

    # ---------------------------------------------------------------- arithmetic

    def _same_currency(self, other: object, op: str) -> Money:
        if not isinstance(other, Money):
            msg = f"cannot apply {op!r} to Money and {type(other).__name__}"
            raise MoneyTypeError(msg)
        if other.currency != self.currency:
            msg = f"{self.currency.code} {op} {other.currency.code}: cross-currency operation"
            raise CurrencyMismatchError(msg)
        return other

    @staticmethod
    def _exact(compute: str, left: Decimal, right: Decimal) -> Decimal:
        try:
            with localcontext(MONEY_CONTEXT):
                if compute == "+":
                    return left + right
                if compute == "-":
                    return left - right
                return left * right
        except (decimal.Inexact, decimal.Rounded):
            msg = f"{left} {compute} {right} is not exactly representable in 76 digits"
            raise MoneyPrecisionError(msg) from None

    def __add__(self, other: Money) -> Money:
        other = self._same_currency(other, "+")
        return Money(self._exact("+", self.amount, other.amount), self.currency)

    def __sub__(self, other: Money) -> Money:
        other = self._same_currency(other, "-")
        return Money(self._exact("-", self.amount, other.amount), self.currency)

    # Unary minus/abs on Decimal round to the AMBIENT context (prec 28 by default), which
    # silently corrupted 29+ digit amounts (found by Hypothesis). copy_negate/copy_abs are
    # exact and context-free.
    def __neg__(self) -> Money:
        return Money(self.amount.copy_negate(), self.currency)

    def __abs__(self) -> Money:
        return Money(self.amount.copy_abs(), self.currency)

    def times(self, factor: Decimal | int) -> Money:
        """Exact product (e.g. by a rate). Unrounded: call ``rounded(policy)`` yourself."""
        given: object = factor  # runtime guard (see __post_init__)
        if isinstance(given, str):
            msg = f"Money.times needs a Decimal or int factor, got str {given!r}"
            raise MoneyTypeError(msg)
        return Money(self._exact("*", self.amount, _to_decimal(factor)), self.currency)

    # ---------------------------------------------------------------- ordering

    def __lt__(self, other: Money) -> bool:
        return self.amount < self._same_currency(other, "<").amount

    def __le__(self, other: Money) -> bool:
        return self.amount <= self._same_currency(other, "<=").amount

    def __gt__(self, other: Money) -> bool:
        return self.amount > self._same_currency(other, ">").amount

    def __ge__(self, other: Money) -> bool:
        return self.amount >= self._same_currency(other, ">=").amount

    # ---------------------------------------------------------------- rounding

    def _minor_exponent(self) -> Decimal:
        return Decimal(1).scaleb(-self.currency.minor_units)

    def rounded(self, policy: RoundingPolicy) -> Money:
        """Round to the currency's ISO-4217 minor units with the policy's explicit mode."""
        mode = policy.mode_for(self.currency)
        with localcontext(Context(prec=MONEY_CONTEXT.prec, traps=[decimal.InvalidOperation])):
            return Money(self.amount.quantize(self._minor_exponent(), rounding=mode), self.currency)

    def is_minor_exact(self) -> bool:
        """True when the amount needs no rounding at the currency's minor units."""
        return self.rounded(RoundingPolicy(default_mode=ROUND_DOWN)).amount == self.amount

    # ---------------------------------------------------------------- canonical form

    def to_canonical(self) -> dict[str, str]:
        return {"amount": canonical_decimal_str(self.amount), "currency": self.currency.code}

    @classmethod
    def from_canonical(cls, data: Mapping[str, object]) -> Money:
        if set(data) != {"amount", "currency"}:
            msg = f"canonical Money needs exactly 'amount' and 'currency', got {sorted(data)}"
            raise MoneyTypeError(msg)
        amount, currency = data["amount"], data["currency"]
        if not isinstance(amount, str) or not isinstance(currency, str):
            msg = "canonical Money fields must be strings"
            raise MoneyTypeError(msg)
        return cls.of(amount, currency)

    def __repr__(self) -> str:
        return f"Money({str(self.amount)!r}, {self.currency.code!r})"
