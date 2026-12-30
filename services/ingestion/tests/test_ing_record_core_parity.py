"""Task 12, step 1: the Rust decoder child against the Python reference, byte for byte.

Every request goes to both: the Python worker (``decode/worker.py``'s ``run``, as the child runs
it) and ``lpi-record-core``. Their exit codes and their whole stdout must be equal: spans,
rejects with their reason codes, and the Arrow IPC stream. The cases are Task 4's own
(``test_ing_record_core``), its bad requests, and 10,000 Hypothesis inputs.

The binary is built only in the Task 12 container (``services/ingestion/record-core/check.sh``),
so these tests are ``slow`` and ``record_core_rust``: never part of ``make check`` or the gate.
A missing binary fails them; nothing is skipped.
"""

from __future__ import annotations

import importlib.util
import io
import os
import subprocess
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Final

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.ingestion.contract.model import SourceContract
from ledgerproof.ingestion.decode import worker
from ledgerproof.ingestion.decode.client import ProcessRecordCore
from ledgerproof.ingestion.decode.frames import MISSING, Column, encode_frame
from ledgerproof.ingestion.decode.protocol import PROTOCOL, encode_request
from ledgerproof.ingestion.decode.reference import ReferenceRecordCore

pytestmark = [pytest.mark.slow, pytest.mark.record_core_rust]

ROOT = Path(__file__).resolve().parents[3]
_CRATE = ROOT / "services" / "ingestion" / "record-core" / "target"
EXE: Final = (
    _CRATE / "x86_64-pc-windows-gnu" / "release" / "lpi-record-core.exe"
    if os.name == "nt"
    else _CRATE / "release" / "lpi-record-core"
)
LIMIT: Final = str(2 * 1024**3)
ARGV: Final = ["--max-rss-bytes", LIMIT]


def _task_4_cases() -> ModuleType:
    """Task 4's module, for its helpers and vectors: the suite imports with ``importlib``."""
    path = Path(__file__).with_name("test_ing_record_core.py")
    spec = importlib.util.spec_from_file_location("ing_record_core_cases", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_cases = _task_4_cases()
SIM_GL: Final[SourceContract] = _cases.SIM_GL
THINGS: Final[SourceContract] = _cases.THINGS
ACCEPTED: Final[bytes] = _cases.ACCEPTED
REJECTED: Final[bytes] = _cases.REJECTED
LONG: Final[list[str]] = _cases.LONG
ID: Final[dict[str, object]] = _cases.ID
CCY: Final[dict[str, object]] = _cases.CCY
record: Final[Callable[..., bytes]] = _cases.record
money: Final[Callable[..., dict[str, object]]] = _cases.money
contract_dict: Final[Callable[..., dict[str, object]]] = _cases.contract_dict
contract_of: Final[Callable[[dict[str, object]], SourceContract]] = _cases.contract_of


@pytest.fixture(scope="module", autouse=True)
def built() -> None:
    assert EXE.is_file(), f"build {EXE.name} first: sh check.sh in the Task 12 container"


def python(request: bytes, argv: list[str] = ARGV) -> tuple[int, bytes]:
    out = io.BytesIO()
    return worker.run(argv, io.BytesIO(request), out, lambda _: True), out.getvalue()


def rust(request: bytes, argv: list[str] = ARGV) -> tuple[int, bytes]:
    done = subprocess.run(
        [str(EXE), *argv], input=request, capture_output=True, env={}, timeout=120, check=False
    )
    return done.returncode, done.stdout


def assert_same(request: bytes, argv: list[str] = ARGV) -> None:
    expected, got = python(request, argv), rust(request, argv)
    assert got[0] == expected[0], f"exit {got[0]}, the reference exits {expected[0]}"
    assert got[1] == expected[1], first_difference(expected[1], got[1])


def first_difference(expected: bytes, got: bytes) -> str:
    at = next((i for i, (a, b) in enumerate(zip(expected, got, strict=False)) if a != b), None)
    at = min(len(expected), len(got)) if at is None else at
    return f"replies differ at byte {at} (lengths {len(expected)} and {len(got)})"


def header(contract: dict[str, object], protocol: str = PROTOCOL, **extra: object) -> bytes:
    fields = {"protocol": protocol, "contract": contract, **extra}
    data = canonical_bytes(fields)  # type: ignore[arg-type]
    return len(data).to_bytes(4, "big") + data


def _raw_header(contract: dict[str, object], version: str) -> bytes:
    """A header whose contract version is the JSON number ``version``, as written."""
    text = header(contract | {"version": 7})[4:].decode()
    assert text.count('"version":7') == 1
    return text.replace('"version":7', f'"version":{version}').encode()


def message(data: bytes) -> bytes:
    return len(data).to_bytes(4, "big") + data


# ------------------------------------------------------------------ Task 4's own cases


def _money_contract() -> SourceContract:
    fields = [ID, money(nullable=True, scale=2), {"name": "ccy", "type": "text", "nullable": True}]
    return contract_of(contract_dict(fields=fields))


def _wide_contract() -> SourceContract:
    fields = [ID] + [{"name": name, "type": "text", "nullable": True} for name in LONG]
    return contract_of(contract_dict(fields=fields))


def _text_contract(nullable: tuple[bool, ...], native_key: list[str]) -> SourceContract:
    names = ["k", "a", "b", "c"]
    fields = [
        {"name": n, "type": "text", "nullable": z} for n, z in zip(names, nullable, strict=True)
    ]
    return contract_of(contract_dict(fields=fields, native_key=native_key))


def _framed(body: bytes) -> bytes:
    return len(body).to_bytes(4, "big") + body


# test_ing_frames: its frame, and every malformed shape after one good record.
FOUR: Final = _text_contract((False, True, True, True), ["k"])
FRAME: Final = b"\x00\x00\x00\x11\x00\x04\x01\x00\x00\x00\x03E-1\x00\x01\x00\x00\x00\x00\x02"
MALFORMED: Final = {
    "short_length": b"\x00\x00\x00",
    "body_without_a_count": _framed(b"\x00"),
    "body_runs_past_the_chunk": FRAME[:-1],
    "fewer_entries_than_counted": _framed(b"\x00\x01"),
    "trailing_byte": _framed(b"\x00\x00\x00"),
    "unknown_tag": _framed(b"\x00\x01\x03"),
    "short_value_length": _framed(b"\x00\x01\x01\x00\x00"),
    "value_runs_past_the_body": _framed(b"\x00\x01\x01\x00\x00\x00\x02a"),
    "length_past_the_largest_record": (16 * 1024 * 1024 - 3).to_bytes(4, "big"),
}
LARGEST: Final = encode_frame([b"L", None, b"x" * (16 * 1024 * 1024 - 32), None])
FRAME_CASES: Final[dict[str, tuple[SourceContract, bytes]]] = {
    "the_fixed_frame": (FOUR, FRAME),
    **{f"frame_{name}": (FOUR, FRAME + bad) for name, bad in MALFORMED.items()},
    "largest_record": (FOUR, FRAME + LARGEST + FRAME),
    "two_part_key": (_text_contract((False, False, True, True), ["a", "k"]), FRAME * 2),
    "key_after_the_rest": (_text_contract((False, True, True, False), ["c", "k"]), FRAME),
    "wrong_column_count_then_junk": (FOUR, FRAME + encode_frame([b"k"]) + b"\x00\x01"),
}


BAD_VALUES: Final[list[dict[str, Column]]] = [
    {"account": None},
    {"account": MISSING},
    {"line_no": b"1.0"},
    {"line_no": b"+1"},
    {"line_no": b" 1"},
    {"line_no": b"9223372036854775808"},
    {"line_no": b"9" * 5000},
    {"line_no": b"\xff"},
    {"currency": b"inr"},
    {"currency": b"\xff"},
    {"amount": b"1,5"},
    {"amount": b"1" * 39},
    {"amount": b"\xff"},
    {"posting_date": b"2026-02-30"},
    {"posting_date": b"20261130"},
    {"posting_date": b"2026-W48-1"},
    {"posting_date": b"\xff"},
    {"posting_date": b"x", "ledger": None},
]

CASES: Final[dict[str, tuple[SourceContract, bytes]]] = {
    "good": (SIM_GL, record()),
    "null_empty_zero_missing": (
        SIM_GL,
        b"".join(record(description=v) for v in (None, b"", b"0", MISSING)),
    ),
    "never_trimmed": (
        SIM_GL,
        record(description=b"a  ") + record(description=b"a\r\nb") + record(description=b"\xff"),
    ),
    **{f"bad_value_{n}": (SIM_GL, record(**v)) for n, v in enumerate(BAD_VALUES)},
    "integer_limits": (
        SIM_GL,
        b"".join(
            record(line_no=v) for v in (b"-9223372036854775808", b"9223372036854775807", b"007")
        ),
    ),
    "nullable_amount_currency_after": (
        _money_contract(),
        encode_frame([b"1", None, None])
        + encode_frame([b"2", b"5", None])
        + encode_frame([b"3", b"5", b"\xff"])
        + encode_frame([b"4", b"5", b"INR"]),
    ),
    "neighbours_survive": (
        SIM_GL,
        record(entry_id=b"E-1")
        + encode_frame([b"short"])
        + record(entry_id=b"E-3")
        + record(amount=b"x")
        + record(entry_id=b"E-5"),
    ),
    "malformed_tail": (SIM_GL, record() + b"\x00\x00\x00\x09junk" + record()),
    "empty": (SIM_GL, b""),
    "widest_scale": (
        contract_of(contract_dict(fields=[ID, CCY, money(scale=38)])),
        encode_frame([b"1", b"USD", b"0." + b"1" * 38]) + encode_frame([b"2", b"USD", b"-5"]),
    ),
    "wide_contract": (_wide_contract(), encode_frame([b"1", *[b"v"] * 40]) * 3),
    "accepted_100k": (THINGS, ACCEPTED),
    "rejected_100k": (THINGS, REJECTED),
    **FRAME_CASES,
}


@pytest.mark.parametrize("case", CASES)
def test_rust_core_matches_the_reference_on_task_4_cases(case: str) -> None:
    contract, chunk = CASES[case]
    assert_same(encode_request(chunk, contract))


GOOD: Final = contract_dict(fields=[ID, CCY, money(scale=38)])
BAD_CONTRACTS: Final[list[dict[str, object]]] = [
    {"fields": [ID, ID]},
    {"fields": []},
    {"native_key": []},
    {"native_key": ["id", "id"]},
    {"native_key": ["absent"]},
    {"fields": [ID | {"nullable": True}]},
    {"object": "a/b"},
    {"version": 0},
    {"version": True},
    {"version": "1"},
    {"extra": 1},
    {"fields": [ID | {"name": "a b"}]},
    {"fields": [ID | {"name": "a..b"}]},
    {"fields": [ID | {"type": "float"}]},
    {"fields": [ID | {"nullable": 0}]},
    {"fields": [ID | {"scale": 2}]},
    {"fields": [ID | {"currency_field": "id"}]},
    {"fields": [ID | {"pii_class": "SECRET"}]},
    {"fields": [ID | {"role": "boss"}]},
    {"fields": [ID | {"unknown": 1}]},
    {"fields": [ID, money(currency_field=None)]},
    {"fields": [ID, money(currency_field="absent")]},
    {"fields": [ID, money(currency_field="amt")]},
    {"fields": [ID, CCY, money(scale=39)]},
    {"fields": [ID, CCY, money(scale=-1)]},
    {"fields": [ID, CCY, money(), ID | {"name": "amt__scale"}]},
]
CHUNK: Final = message(encode_frame([b"1", b"USD", b"2"]))
REQUESTS: Final[dict[str, tuple[bytes, list[str]]]] = {
    "good": (header(GOOD) + CHUNK, ARGV),
    **{f"bad_contract_{n}": (header(GOOD | c) + CHUNK, ARGV) for n, c in enumerate(BAD_CONTRACTS)},
    "wrong_protocol": (header(GOOD, "lp/l01/decode/2") + CHUNK, ARGV),
    "not_json": (message(b"{") + CHUNK, ARGV),
    "not_an_object": (message(b"[]") + CHUNK, ARGV),
    "extra_header_key": (header(GOOD, x=1) + CHUNK, ARGV),
    "largest_version": (header(GOOD | {"version": 2**53 - 1}) + CHUNK, ARGV),
    **{
        f"version_{v}": (message(_raw_header(GOOD, version=v)) + CHUNK, ARGV)
        for v in ("9007199254740992", "18446744073709551616", "1.0", "1e0", "-1")
    },
    "no_contract": (message(canonical_bytes({"protocol": PROTOCOL})) + CHUNK, ARGV),
    "nothing": (b"", ARGV),
    "short_length": (b"\x00\x00", ARGV),
    "header_cut_short": (header(GOOD)[:-3], ARGV),
    "no_chunk": (header(GOOD), ARGV),
    "chunk_cut_short": (header(GOOD) + CHUNK[:-2], ARGV),
    "header_over_1_mib": ((2**20 + 1).to_bytes(4, "big"), ARGV),
    "chunk_over_64_mib": (header(GOOD) + (2**26 + 1).to_bytes(4, "big"), ARGV),
    "no_limit_argument": (header(GOOD) + CHUNK, []),
    "zero_limit": (header(GOOD) + CHUNK, ["--max-rss-bytes", "0"]),
    "limit_not_a_number": (header(GOOD) + CHUNK, ["--max-rss-bytes", "2G"]),
    "other_flag": (header(GOOD) + CHUNK, ["--max-bytes", LIMIT]),
}


@pytest.mark.parametrize("case", REQUESTS)
def test_rust_core_exits_like_the_reference(case: str) -> None:
    request, argv = REQUESTS[case]
    assert_same(request, argv)


def test_the_parent_accepts_the_rust_child() -> None:
    """The real parent path: the Rust child's reply passes every check ``client.py`` makes."""
    chunk = CASES["neighbours_survive"][1]
    reference = ReferenceRecordCore().decode(chunk, SIM_GL)
    got = ProcessRecordCore(argv=[str(EXE), *ARGV]).decode(chunk, SIM_GL)
    assert got.rows.equals(reference.rows)
    assert (got.spans, got.rejects) == (reference.spans, reference.rejects)


# ------------------------------------------------------------------ 10,000 generated inputs

_TYPES: Final = ("text", "integer", "amount", "date")
_DIGITS: Final = st.text("0123456789", min_size=1, max_size=45)
_JUNK: Final = st.binary(max_size=12)


def _integers() -> st.SearchStrategy[bytes]:
    plain = st.integers(min_value=-(2**70), max_value=2**70).map(lambda n: str(n).encode())
    padded = st.tuples(st.sampled_from(["", "-"]), _DIGITS).map(lambda p: (p[0] + p[1]).encode())
    return st.one_of(plain, padded, _JUNK)


def _dates() -> st.SearchStrategy[bytes]:
    real = st.dates().map(lambda d: d.isoformat().encode())
    shaped = st.from_regex(rb"\A[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
    return st.one_of(real, shaped, _JUNK)


def _amounts() -> st.SearchStrategy[bytes]:
    shaped = st.from_regex(rb"\A-?[0-9]{1,45}(\.[0-9]{0,42})?\Z")
    decimal = st.decimals(allow_nan=False, allow_infinity=False, places=4).map(
        lambda d: format(Decimal(d), "f").encode()
    )
    return st.one_of(shaped, decimal, _JUNK)


def _texts() -> st.SearchStrategy[bytes]:
    return st.one_of(st.text(max_size=12).map(str.encode), _JUNK)


_CURRENCIES: Final = st.one_of(
    st.sampled_from([b"USD", b"INR", b"usd", b"US", b"USDX", b"\xc3\xa9UR", b""]), _JUNK
)
_VALUES: Final = {"text": _texts(), "integer": _integers(), "amount": _amounts(), "date": _dates()}


@st.composite
def requests(draw: st.DrawFn) -> bytes:
    """A valid contract of 1 to 6 fields and a chunk of framed records, some of them wrong."""
    kinds = draw(st.lists(st.sampled_from(_TYPES), min_size=0, max_size=5))
    fields: list[dict[str, object]] = [{"name": "k", "type": "text", "nullable": False}]
    if "amount" in kinds:
        fields.append({"name": "ccy", "type": "text", "nullable": draw(st.booleans())})
    for n, kind in enumerate(kinds):
        field: dict[str, object] = {"name": f"f{n}", "type": kind, "nullable": draw(st.booleans())}
        if kind == "amount":
            field["currency_field"] = "ccy"
            field["scale"] = draw(st.none() | st.integers(min_value=0, max_value=38))
        fields.append(field)
    contract = contract_of(contract_dict(fields=fields, native_key=["k"]))

    def cell(field: dict[str, object]) -> Column:
        kind = draw(st.sampled_from(["value"] * 8 + ["null", "missing"]))
        if kind == "null":
            return None
        if kind == "missing":
            return MISSING
        if field["name"] == "ccy":
            return draw(_CURRENCIES)
        return draw(_VALUES[str(field["type"])])

    records = []
    for _ in range(draw(st.integers(min_value=0, max_value=8))):
        columns = [cell(f) for f in fields]
        if draw(st.integers(min_value=0, max_value=9)) == 0:  # the wrong column count
            columns = columns[: draw(st.integers(min_value=0, max_value=len(columns)))]
        records.append(encode_frame(columns))
    tail = draw(st.sampled_from([b""] * 6 + [b"\x00", b"\x00\x00\x00\x09junk"]) | _JUNK)
    return encode_request(b"".join(records) + tail, contract)


@settings(max_examples=10_000, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(request=requests())
def test_rust_core_matches_python_reference(request: bytes) -> None:
    assert_same(request)
