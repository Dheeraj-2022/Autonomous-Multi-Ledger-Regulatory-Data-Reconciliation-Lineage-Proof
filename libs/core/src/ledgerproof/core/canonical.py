"""RFC 8785 (JCS) canonical JSON: the only byte form Ledgerproof ever hashes (ADR-0003).

Two entry points share one serializer, so they cannot disagree on escaping or key order:

* ``canonical_bytes(value)`` turns domain values into canonical UTF-8 bytes. Binary floats
  are refused anywhere in the tree; Decimals become value-based strings; datetimes become
  UTC microsecond ``Z`` strings; integers must sit in the I-JSON safe range.
* ``jcs_canonicalize(json_text)`` turns arbitrary JSON text (e.g. a counterparty's signed
  payload) into RFC 8785 bytes. There, numbers are IEEE-754 doubles *by definition of the
  RFC*. That path exists for conformance and third-party hashes, never for money (I-1).
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Context, Decimal
from enum import Enum
from numbers import Number
from typing import Final, NoReturn, TypeAlias
from uuid import UUID

from ledgerproof.core.decimals import canonical_decimal_str
from ledgerproof.core.money import Money

__all__ = [
    "CANONICAL_FORM_VERSION",
    "MAX_SAFE_INTEGER",
    "CanonicalValue",
    "CanonicalizationError",
    "UnsupportedTypeError",
    "canonical_bytes",
    "canonical_datetime_str",
    "jcs_canonicalize",
]

CANONICAL_FORM_VERSION: Final = "lp-c14n/1"
"""Identifies this canonical form. Any change to the output bytes needs a new value + ADR."""

MAX_SAFE_INTEGER: Final = 2**53 - 1
"""I-JSON (RFC 7493 section 2.2) interoperable integer bound."""

# Classic TypeAlias, not a PEP 695 `type` statement: that syntax degrades semgrep's
# parsing of the whole file (tools/tests/test_tools_syntax_guard.py).
CanonicalValue: TypeAlias = (  # noqa: UP040
    bool
    | int
    | str
    | Decimal
    | datetime
    | date
    | UUID
    | Enum
    | Money
    | Sequence["CanonicalValue"]
    | Mapping[str, "CanonicalValue"]
    | None
)


class CanonicalizationError(ValueError):
    """The value has no canonical form under RFC 8785 plus Ledgerproof's rules."""


class UnsupportedTypeError(CanonicalizationError, TypeError):
    """The value's type is not accepted at all (float, bytes, set, time, ...)."""


# JSON.stringify escaping, which RFC 8785 section 3.2.2.2 adopts: the two-character
# forms where they exist, lowercase \u00xx for other C0 controls, everything else literal.
_ESCAPES: Final[Mapping[int, str]] = {
    **{code: f"\\u{code:04x}" for code in range(0x20)},
    0x08: "\\b",
    0x09: "\\t",
    0x0A: "\\n",
    0x0C: "\\f",
    0x0D: "\\r",
    0x22: '\\"',
    0x5C: "\\\\",
}
_NOT_ARRAYS: Final = (str, bytes, bytearray, memoryview)
_MAX_DOUBLE_DIGITS: Final = 17  # repr() of a double never needs more significant digits


@dataclass(frozen=True, slots=True)
class _JsonNumber:
    """A number parsed by ``jcs_canonicalize``, already rendered in ES6 form."""

    text: str


def canonical_bytes(value: CanonicalValue) -> bytes:
    """Return the RFC 8785 UTF-8 bytes of a domain value; the input to every hash."""
    out: list[str] = []
    try:
        _emit(value, out)
    except RecursionError as exc:
        msg = "value is nested too deeply to canonicalize"
        raise CanonicalizationError(msg) from exc
    return _encode("".join(out))


def jcs_canonicalize(json_text: str | bytes) -> bytes:
    """Canonicalize JSON text per RFC 8785; numbers are IEEE-754 doubles on this path."""
    if isinstance(json_text, bytes):
        try:
            json_text = json_text.decode("utf-8")
        except UnicodeDecodeError as exc:
            msg = "JSON text must be UTF-8 (RFC 8259 section 8.1)"
            raise CanonicalizationError(msg) from exc
    out: list[str] = []
    try:
        tree = json.loads(
            json_text,
            parse_float=_parse_number,
            parse_int=_parse_number,
            parse_constant=_reject_constant,
            object_pairs_hook=_unique_object,
        )
        _emit(tree, out)
    except RecursionError as exc:
        msg = "JSON is nested too deeply to canonicalize"
        raise CanonicalizationError(msg) from exc
    except json.JSONDecodeError as exc:
        msg = f"invalid JSON: {exc}"
        raise CanonicalizationError(msg) from exc
    return _encode("".join(out))


def canonical_datetime_str(value: datetime) -> str:
    """Return ``YYYY-MM-DDTHH:MM:SS.ffffffZ`` in UTC; naive datetimes are refused."""
    given: object = value  # runtime guard: callers at boundaries may be untyped
    if not isinstance(given, datetime):
        msg = f"expected an aware datetime, got {type(given).__name__}"
        raise UnsupportedTypeError(msg)
    if value.utcoffset() is None:
        msg = "naive datetime is not an instant: attach an explicit timezone"
        raise CanonicalizationError(msg)
    try:
        utc = value.astimezone(UTC)
    except OverflowError as exc:
        msg = f"datetime {value.isoformat()} is out of range once converted to UTC"
        raise CanonicalizationError(msg) from exc
    return utc.replace(tzinfo=None).isoformat(timespec="microseconds") + "Z"


# ------------------------------------------------------------------------- serializer


def _emit(value: object, out: list[str]) -> None:
    if isinstance(value, Enum):
        value = value.value
    elif isinstance(value, Money):
        value = value.to_canonical()
    if isinstance(value, Mapping):
        _emit_object(value, out)
    elif isinstance(value, Sequence) and not isinstance(value, _NOT_ARRAYS):
        _emit_array(value, out)
    else:
        out.append(_scalar(value))


def _emit_object(value: Mapping[object, object], out: list[str]) -> None:
    members: list[tuple[bytes, str, object]] = []
    for key, item in value.items():
        if not isinstance(key, str):
            msg = f"object keys must be str, got {type(key).__name__}"
            raise UnsupportedTypeError(msg)
        text = str.__str__(key)  # a StrEnum key contributes its plain string value
        members.append((_utf16_sort_key(text), text, item))
    members.sort(key=lambda member: member[0])
    out.append("{")
    previous: bytes | None = None
    for sort_key, text, item in members:
        if sort_key == previous:
            msg = "duplicate object key: not valid I-JSON (RFC 7493 section 2.3)"
            raise CanonicalizationError(msg)
        if previous is not None:
            out.append(",")
        previous = sort_key
        out.append(_quote(text))
        out.append(":")
        _emit(item, out)
    out.append("}")


def _emit_array(value: Sequence[object], out: list[str]) -> None:
    out.append("[")
    for index, item in enumerate(value):
        if index:
            out.append(",")
        _emit(item, out)
    out.append("]")


def _scalar(value: object) -> str:  # noqa: PLR0911 (one flat type dispatch, kept auditable)
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, _JsonNumber):
        return value.text
    if isinstance(value, int):
        return _int_text(value)
    if isinstance(value, str):
        return _quote(value)
    if isinstance(value, Decimal):
        return _quote(_decimal_text(value))
    if isinstance(value, datetime):
        return _quote(canonical_datetime_str(value))
    if isinstance(value, date):
        return _quote(value.isoformat())
    if isinstance(value, UUID):
        return _quote(str(value))
    if isinstance(value, Number):
        msg = f"{type(value).__name__} is not allowed in canonical JSON: use Decimal (I-1)"
        raise UnsupportedTypeError(msg)
    msg = f"{type(value).__name__} has no canonical JSON form"
    raise UnsupportedTypeError(msg)


def _int_text(value: int) -> str:
    if not -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER:
        # bit_length, not the value: str() of a huge int can itself raise.
        msg = (
            f"{value.bit_length()}-bit integer is outside the I-JSON safe range "
            "+/-(2**53-1): send it as a string or Decimal"
        )
        raise CanonicalizationError(msg)
    return str(int(value))


def _decimal_text(value: Decimal) -> str:
    try:
        return canonical_decimal_str(value)
    except ValueError as exc:
        raise CanonicalizationError(str(exc)) from exc


def _quote(text: str) -> str:
    return '"' + text.translate(_ESCAPES) + '"'


def _utf16_sort_key(key: str) -> bytes:
    # Big-endian UTF-16 bytes compare exactly like the code-unit order RFC 8785
    # section 3.2.3 requires; surrogatepass defers lone-surrogate errors to _encode.
    return key.encode("utf-16-be", "surrogatepass")


def _encode(text: str) -> bytes:
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError as exc:
        msg = "string contains a lone surrogate: not valid I-JSON (RFC 7493 section 2.1)"
        raise CanonicalizationError(msg) from exc


# ------------------------------------------------------------------ jcs parse hooks


def _parse_number(token: str) -> _JsonNumber:
    # RFC 8785 section 3.2.2.3 defines JSON numbers as IEEE-754 doubles serialized like
    # ECMAScript Number.prototype.toString. This is the single binary-float use in
    # Ledgerproof source; it verifies third-party JCS bytes and never touches money (I-1).
    double = float(token)  # nosemgrep: lp-float-ban -- RFC 8785 conformance, never money
    if not math.isfinite(double):
        msg = "number overflows an IEEE-754 double: not valid I-JSON"
        raise CanonicalizationError(msg)
    # repr() yields the shortest digit string that round-trips; that is ES6's (k, n, s).
    # Zero needs no special case: 0.0 and -0.0 both normalize to digits "0", n = 1 -> "0".
    shortest = Decimal(repr(abs(double))).normalize(Context(prec=_MAX_DOUBLE_DIGITS))
    _, digit_tuple, exponent = shortest.as_tuple()
    digits = "".join(map(str, digit_tuple))
    k = len(digits)
    n = int(exponent) + k
    if k <= n <= 21:  # noqa: PLR2004 (ECMA-262 Number::toString thresholds)
        text = digits + "0" * (n - k)
    elif 0 < n <= 21:  # noqa: PLR2004
        text = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:  # noqa: PLR2004
        text = "0." + "0" * -n + digits
    else:
        mantissa = digits if k == 1 else digits[0] + "." + digits[1:]
        text = f"{mantissa}e{n - 1:+d}"
    return _JsonNumber(("-" if double < 0 else "") + text)


def _reject_constant(name: str) -> NoReturn:
    msg = f"{name} is not a JSON number (RFC 8785 section 3.2.2.3)"
    raise CanonicalizationError(msg)


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        msg = "duplicate object key: not valid I-JSON (RFC 7493 section 2.3)"
        raise CanonicalizationError(msg)
    return obj
