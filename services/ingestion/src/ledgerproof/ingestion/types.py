"""Exact amounts and identifiers (design.md section 3, ADR-0009). A money module."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import NewType

from ledgerproof.ingestion.errors import IngestError, ReasonCode, is_safe_identifier

MAX_DIGITS = 38  # the widest DECIMAL every consumer reads exactly
_LIMIT = 10**MAX_DIGITS
# Room for a sign, a point and source zero padding; checked before int() sees the text.
_MAX_TEXT = 128
_AMOUNT = re.compile(r"(-?[0-9]+)(?:\.([0-9]+))?")
_CURRENCY = re.compile(r"[A-Z]{3}")

# Build each identifier from checked_identifier(), for example TenantId(checked_identifier(x)).
TenantId = NewType("TenantId", str)
LegalEntity = NewType("LegalEntity", str)
SourceId = NewType("SourceId", str)
ObjectName = NewType("ObjectName", str)
Ledger = NewType("Ledger", str)
Period = NewType("Period", str)
CloseEpoch = NewType("CloseEpoch", int)


def checked_identifier(text: str) -> str:
    if not is_safe_identifier(text):
        raise IngestError(ReasonCode.IDENTIFIER_UNSAFE)
    return text


def checked_close_epoch(number: int) -> CloseEpoch:
    if type(number) is not int or number < 1:
        raise IngestError(ReasonCode.CLOSE_EPOCH_INVALID)
    return CloseEpoch(number)


def _check_scale(scale: int) -> None:
    if type(scale) is not int or not 0 <= scale <= MAX_DIGITS:
        raise IngestError(ReasonCode.AMOUNT_UNREPRESENTABLE)


@dataclass(frozen=True, slots=True, repr=False)
class Amount:
    """``unscaled * 10**-scale`` in ``currency``. The scale is kept: 1.10 is not 1.1.

    The currency is checked for shape only. A source may hold codes the core currency table
    refuses, and capture must not lose them.
    """

    unscaled: int
    scale: int
    currency: str

    def __repr__(self) -> str:
        """Never the figure: this text reaches logs and errors. ``str`` uses it too."""
        return f"Amount(scale={self.scale}, currency={self.currency!r})"

    def __post_init__(self) -> None:
        _check_scale(self.scale)
        if type(self.unscaled) is not int or not -_LIMIT < self.unscaled < _LIMIT:
            raise IngestError(ReasonCode.AMOUNT_UNREPRESENTABLE)
        if type(self.currency) is not str or _CURRENCY.fullmatch(self.currency) is None:
            raise IngestError(ReasonCode.CURRENCY_MALFORMED)

    @classmethod
    def from_text(cls, text: str, currency: str, scale: int | None) -> Amount:
        """Parse plain ASCII decimal text exactly; nothing is ever rounded.

        ``scale=None`` takes the number of decimals in the text. A declared scale pads fewer
        decimals and refuses more, even when the extra digits are zeros.
        """
        match = _AMOUNT.fullmatch(text) if len(text) <= _MAX_TEXT else None
        if match is None:
            raise IngestError(ReasonCode.AMOUNT_UNREPRESENTABLE)
        whole, fraction = match[1], match[2] or ""
        if scale is None:
            scale = len(fraction)
        _check_scale(scale)
        if len(fraction) > scale:
            raise IngestError(ReasonCode.AMOUNT_UNREPRESENTABLE)
        # Minus zero becomes zero here; the original bytes keep the source's own text.
        return cls(int(whole + fraction.ljust(scale, "0")), scale, currency)

    def to_text(self) -> str:
        digits = str(abs(self.unscaled)).rjust(self.scale + 1, "0")
        point = len(digits) - self.scale
        fraction = "." + digits[point:] if self.scale else ""
        return ("-" if self.unscaled < 0 else "") + digits[:point] + fraction

    def to_canonical(self) -> dict[str, str | int]:
        return {"unscaled": str(self.unscaled), "scale": self.scale, "currency": self.currency}
