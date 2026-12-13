"""canonical_bytes (domain values) and jcs_canonicalize (raw JSON) against RFC 8785."""

from __future__ import annotations

import json
import struct
from collections.abc import Iterator, Mapping
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from enum import Enum, IntEnum, StrEnum
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerproof.core.canonical import (
    CANONICAL_FORM_VERSION,
    MAX_SAFE_INTEGER,
    CanonicalizationError,
    CanonicalValue,
    UnsupportedTypeError,
    canonical_bytes,
    canonical_datetime_str,
    jcs_canonicalize,
)
from ledgerproof.core.money import Money

VECTORS = Path(__file__).parent / "vectors" / "rfc8785"
VECTOR_NAMES = sorted(p.stem for p in (VECTORS / "input").glob("*.json"))
APPENDIX_B: list[dict[str, str | None]] = json.loads(
    (VECTORS / "appendix_b.json").read_text(encoding="utf-8")
)
FINITE_ROWS = [r for r in APPENDIX_B if r["json"] is not None]


def nested_list(depth: int) -> list[object]:
    out: list[object] = []
    for _ in range(depth):
        out = [out]
    return out


# ------------------------------------------------------------------ RFC 8785 conformance


def test_vector_set_is_complete() -> None:
    assert VECTOR_NAMES == ["arrays", "french", "structures", "unicode", "values", "weird"]
    assert len(APPENDIX_B) == 26
    assert len(FINITE_ROWS) == 24


def test_canonical_form_version_is_pinned() -> None:
    # Changing the canonical form re-hashes every record: new version + ADR required.
    assert CANONICAL_FORM_VERSION == "lp-c14n/1"


@pytest.mark.parametrize("name", VECTOR_NAMES)
def test_rfc8785_vector_files(name: str) -> None:
    source = (VECTORS / "input" / f"{name}.json").read_bytes()
    expected = (VECTORS / "output" / f"{name}.json").read_bytes()
    assert jcs_canonicalize(source) == expected
    assert jcs_canonicalize(source.decode("utf-8")) == expected


@pytest.mark.parametrize("row", FINITE_ROWS, ids=[str(r["ieee754_hex"]) for r in FINITE_ROWS])
def test_rfc8785_appendix_b_numbers(row: dict[str, str | None]) -> None:
    (value,) = struct.unpack(">d", bytes.fromhex(str(row["ieee754_hex"])))
    # Three different spellings of the same double must all canonicalize identically.
    for text in (repr(value), f"{value:.17e}", f"{value:.25g}"):
        assert jcs_canonicalize(f"[{text}]") == f"[{row['json']}]".encode(), text


def test_rfc8785_appendix_b_non_finite_rows_are_rejected() -> None:
    rows = {str(r["ieee754_hex"]) for r in APPENDIX_B if r["json"] is None}
    assert rows == {"7fffffffffffffff", "7ff0000000000000"}  # NaN, Infinity
    for literal in ("NaN", "Infinity", "-Infinity", "1e400", "-1e400"):
        with pytest.raises(CanonicalizationError):
            jcs_canonicalize(f"[{literal}]")


def test_rfc8785_section_3_2_3_key_sort_by_utf16_code_units() -> None:
    source = '{"\\u20ac":1,"\\r":2,"\\ufb33":3,"1":4,"\\ud83d\\ude00":5,"\\u0080":6,"\\u00f6":7}'
    keys = list(json.loads(jcs_canonicalize(source)))
    assert keys == ["\r", "1", "\u0080", "\u00f6", "\u20ac", "\U0001f600", "\ufb33"]


def test_jcs_numbers_are_ieee754_doubles() -> None:
    assert jcs_canonicalize("[10000000000000000000000]") == b"[1e+22]"
    assert jcs_canonicalize("[1.0, -0, 100, 1E2, 0.000001, 1e-7, 1e21, 123e18]") == (
        b"[1,0,100,100,0.000001,1e-7,1e+21,123000000000000000000]"
    )


@pytest.mark.parametrize(
    "bad",
    [
        '{"a":1,"a":2}',
        '"\\ud800"',
        '{"\\udc00":1}',
        "[NaN]",
        "",
        "{",
        "[1,]",
        b"\xff",
        b"\xef\xbb\xbf[]",
    ],
)
def test_jcs_rejects_ijson_violations_and_bad_json(bad: str | bytes) -> None:
    with pytest.raises(CanonicalizationError):
        jcs_canonicalize(bad)


def test_jcs_rejects_hostile_nesting_depth() -> None:
    with pytest.raises(CanonicalizationError, match="nest"):
        jcs_canonicalize("[" * 100_000 + "]" * 100_000)


# ------------------------------------------------------------------ domain values


class Colour(Enum):
    RED = "red"


class Kind(StrEnum):
    TXN = "TXN"


class Level(IntEnum):
    HIGH = 3


class DuplicateKeyMapping(Mapping[str, int]):
    """Breaks the Mapping contract on purpose: iterates the same key twice."""

    def __getitem__(self, key: str) -> int:
        return 1

    def __iter__(self) -> Iterator[str]:
        return iter(["a", "a"])

    def __len__(self) -> int:
        return 2


def test_canonical_bytes_shapes_and_sorting() -> None:
    payload: dict[str, CanonicalValue] = {
        "b": [1, True, False, None, "x"],
        "a": {"z": Decimal("1.10"), "y": date(2026, 1, 31)},
        "€": UUID("0190C2A0-0000-7000-8000-000000000001"),
        "m": Money.of("12.50", "INR"),
        "e": (Colour.RED, Kind.TXN, Level.HIGH),
        "t": datetime(2026, 3, 1, 9, 30, tzinfo=UTC),
        Kind.TXN: "enum key",
    }
    assert (
        canonical_bytes(payload)
        == (
            '{"TXN":"enum key","a":{"y":"2026-01-31","z":"1.1"},"b":[1,true,false,null,"x"],'
            '"e":["red","TXN",3],"m":{"amount":"12.5","currency":"INR"},'
            '"t":"2026-03-01T09:30:00.000000Z","€":"0190c2a0-0000-7000-8000-000000000001"}'
        ).encode()
    )


def test_canonical_bytes_sorts_keys_by_utf16_not_code_point() -> None:
    assert canonical_bytes({"\ufb33": 1, "\U0001f600": 2}) == (
        '{"\U0001f600":2,"\ufb33":1}'.encode()
    )


def test_canonical_bytes_string_escaping_matches_jcs() -> None:
    payload = {"k": ["\u0007", "\u20ac", '"q"', "a\\b", "\u007f", "\b\t\n\f\r", "\u2028"]}
    out = canonical_bytes(payload)
    assert jcs_canonicalize(out) == out
    assert out == (
        b'{"k":["\\u0007","\xe2\x82\xac","\\"q\\"","a\\\\b","\x7f",'
        b'"\\b\\t\\n\\f\\r","\xe2\x80\xa8"]}'
    )


def test_canonical_bytes_accepts_mapping_proxy() -> None:
    assert canonical_bytes(MappingProxyType({"a": 1})) == b'{"a":1}'


def test_canonical_bytes_rejects_duplicate_keys_from_a_broken_mapping() -> None:
    with pytest.raises(CanonicalizationError, match="duplicate"):
        canonical_bytes(DuplicateKeyMapping())


def json_trees(leaves: st.SearchStrategy[object]) -> st.SearchStrategy[object]:
    return st.recursive(
        leaves,
        lambda kids: (
            st.lists(kids, max_size=4) | st.dictionaries(st.text(max_size=5), kids, max_size=4)
        ),
        max_leaves=12,
    )


safe_leaves: st.SearchStrategy[object] = (
    st.none()
    | st.booleans()
    | st.integers(-MAX_SAFE_INTEGER, MAX_SAFE_INTEGER)
    | st.text(alphabet=st.characters(codec="utf-8"), max_size=8)  # no lone surrogates
)


@given(json_trees(safe_leaves))
def test_canonical_bytes_is_valid_jcs_for_plain_json(tree: object) -> None:
    out = canonical_bytes(tree)  # type: ignore[arg-type]
    assert jcs_canonicalize(out) == out
    assert json.loads(out) == tree


@given(json_trees(safe_leaves), st.floats(), st.lists(st.booleans(), max_size=6))
def test_canonical_rejects_float_anywhere(tree: object, value: float, path: list[bool]) -> None:
    poisoned: object = value
    for as_list in path:
        poisoned = [tree, poisoned] if as_list else {"t": tree, "x": poisoned}
    with pytest.raises(UnsupportedTypeError, match="float"):
        canonical_bytes(poisoned)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "value",
    [
        b"bytes",
        bytearray(b"x"),
        memoryview(b"x"),
        {1, 2},
        frozenset(),
        object(),
        Fraction(1, 3),
        complex(1, 2),
        time(9, 30),
        {1: "non-str key"},
        {Colour.RED: "plain-enum key"},
    ],
)
def test_canonical_rejects_unsupported_types(value: object) -> None:
    with pytest.raises(UnsupportedTypeError):
        canonical_bytes(value)  # type: ignore[arg-type]


def test_unsupported_type_error_is_both_type_and_value_error() -> None:
    assert issubclass(UnsupportedTypeError, CanonicalizationError)
    assert issubclass(UnsupportedTypeError, TypeError)
    assert issubclass(CanonicalizationError, ValueError)


def test_canonical_decimal_is_value_based() -> None:
    assert canonical_bytes(Decimal("1.10")) == canonical_bytes(Decimal("1.1")) == b'"1.1"'
    assert canonical_bytes(Decimal("1E+2")) == b'"100"'
    assert canonical_bytes(Decimal("-0")) == b'"0"'
    for bad in ("NaN", "sNaN", "Infinity"):
        with pytest.raises(CanonicalizationError, match="finite"):
            canonical_bytes(Decimal(bad))


@pytest.mark.parametrize("value", [MAX_SAFE_INTEGER + 1, -MAX_SAFE_INTEGER - 1, 2**64])
def test_canonical_int_range(value: int) -> None:
    with pytest.raises(CanonicalizationError, match="I-JSON"):
        canonical_bytes(value)
    assert canonical_bytes(MAX_SAFE_INTEGER) == b"9007199254740991"
    assert canonical_bytes(-MAX_SAFE_INTEGER) == b"-9007199254740991"


@pytest.mark.parametrize("value", ["\ud800", ["a\udfffb"], {"\ud800": 1}])
def test_canonical_lone_surrogate_rejected(value: object) -> None:
    with pytest.raises(CanonicalizationError, match="surrogate"):
        canonical_bytes(value)  # type: ignore[arg-type]


def test_canonical_bytes_rejects_hostile_nesting_depth() -> None:
    with pytest.raises(CanonicalizationError, match="nest"):
        canonical_bytes(nested_list(100_000))  # type: ignore[arg-type]


# ------------------------------------------------------------------ datetimes


def test_canonical_datetime_utc_micro_z() -> None:
    ist = timezone(timedelta(hours=5, minutes=30))
    nyc = timezone(timedelta(hours=-5))
    assert canonical_datetime_str(datetime(2026, 1, 1, 5, 30, tzinfo=ist)) == (
        "2026-01-01T00:00:00.000000Z"
    )
    assert canonical_datetime_str(datetime(2025, 12, 31, 19, 0, tzinfo=nyc)) == (
        "2026-01-01T00:00:00.000000Z"
    )
    assert canonical_datetime_str(datetime(2026, 1, 1, 0, 0, 0, 7, tzinfo=UTC)) == (
        "2026-01-01T00:00:00.000007Z"
    )
    assert canonical_datetime_str(datetime(999, 1, 2, 3, 4, 5, tzinfo=UTC)) == (
        "0999-01-02T03:04:05.000000Z"
    )


def test_canonical_datetime_rejects_naive() -> None:
    with pytest.raises(CanonicalizationError, match="naive"):
        canonical_datetime_str(datetime(2026, 1, 1))  # noqa: DTZ001
    with pytest.raises(CanonicalizationError, match="naive"):
        canonical_bytes({"t": datetime(2026, 1, 1)})  # noqa: DTZ001


def test_canonical_datetime_rejects_out_of_range_after_utc_conversion() -> None:
    plus5 = timezone(timedelta(hours=5))
    with pytest.raises(CanonicalizationError, match="range"):
        canonical_datetime_str(datetime(1, 1, 1, 0, 0, tzinfo=plus5))


def test_canonical_datetime_rejects_non_datetime() -> None:
    with pytest.raises(UnsupportedTypeError):
        canonical_datetime_str(date(2026, 1, 1))  # type: ignore[arg-type]


@given(st.datetimes(timezones=st.just(UTC)))
def test_canonical_datetime_roundtrips(value: datetime) -> None:
    text = canonical_datetime_str(value)
    assert len(text) == 27
    assert text.endswith("Z")
    assert datetime.fromisoformat(text) == value
