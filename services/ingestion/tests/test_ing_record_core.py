"""The source contract, the reference decoder and the parent's distrust of the decoder child."""

from __future__ import annotations

import dataclasses
import io
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import tracemalloc
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import IO, Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.ingestion.contract.model import ContractError, SourceContract, load_contract
from ledgerproof.ingestion.decode import client, protocol, worker
from ledgerproof.ingestion.decode.client import ProcessRecordCore
from ledgerproof.ingestion.decode.frames import (
    MAX_CHUNK_BYTES,
    MISSING,
    Missing,
    encode_frame,
    iter_frames,
    split_records,
)
from ledgerproof.ingestion.decode.protocol import (
    DecodeResult,
    RecordCore,
    Reject,
    decode_reply,
    encode_reply,
    encode_request,
    read_message,
    write_message,
)
from ledgerproof.ingestion.decode.reference import ReferenceRecordCore, arrow_schema
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.proof.commit import leaf_entry, record_salt

ROOT = Path(__file__).resolve().parents[3]
SCHEMA_PATH = ROOT / "config" / "schemas" / "source-contract.v1.schema.json"
SIM_GL_PATH = ROOT / "config" / "sources" / "sim_gl.v1.yaml"
FAKE = Path(__file__).with_name("ing_fake_decoder.py")
SIM_GL = load_contract(SIM_GL_PATH, SCHEMA_PATH)
REFERENCE = ReferenceRecordCore()

Column = bytes | None | Missing
GOOD: dict[str, Column] = {
    "entry_id": b"E-1",
    "line_no": b"1",
    "legal_entity": b"LE-TEST",
    "ledger": b"GL",
    "period": b"2026-11",
    "account": b"1000",
    "currency": b"INR",
    "side": b"D",
    "amount": b"-1.10",
    "posting_date": b"2026-11-30",
    "description": b"synthetic",
}


def record(**overrides: Column) -> bytes:
    values = GOOD | overrides
    return encode_frame([values[field.name] for field in SIM_GL.fields])


def decode(*records: bytes) -> DecodeResult:
    return REFERENCE.decode(b"".join(records), SIM_GL)


def code_of(call: Callable[[], object]) -> ReasonCode:
    with pytest.raises(IngestError) as caught:
        call()
    return caught.value.code


def contract_dict(**changes: object) -> dict[str, object]:
    base: dict[str, object] = {
        "object": "things",
        "version": 1,
        "native_key": ["id"],
        "fields": [{"name": "id", "type": "text", "nullable": False}],
    }
    return base | changes


def contract_of(data: dict[str, object]) -> SourceContract:
    return SourceContract.model_validate_json(json.dumps(data))


# ------------------------------------------------------------------------------ contract


def test_sim_gl_contract_is_the_ruled_one() -> None:
    assert (SIM_GL.object, SIM_GL.version) == ("journal_lines", 1)
    assert [(f.name, f.type, f.nullable) for f in SIM_GL.fields] == [
        ("entry_id", "text", False),
        ("line_no", "integer", False),
        ("legal_entity", "text", False),
        ("ledger", "text", False),
        ("period", "text", False),
        ("account", "text", False),
        ("currency", "text", False),
        ("side", "text", False),
        ("amount", "amount", False),
        ("posting_date", "date", False),
        ("description", "text", True),
    ]
    assert SIM_GL.native_key == ("entry_id", "line_no")
    assert SIM_GL.key_positions == (0, 1)
    by_name = {f.name: f for f in SIM_GL.fields}
    assert by_name["amount"].currency_field == "currency"
    assert by_name["amount"].scale is None
    assert by_name["description"].pii_class == "SENSITIVE"
    assert {f.pii_class for f in SIM_GL.fields if f.name != "description"} <= {"PUBLIC", "INTERNAL"}


def test_fingerprint_is_computed_and_ignores_explicit_defaults() -> None:
    plain = contract_of(contract_dict())
    explicit = contract_of(
        contract_dict(
            fields=[
                {
                    "name": "id",
                    "type": "text",
                    "nullable": False,
                    "scale": None,
                    "currency_field": None,
                    "pii_class": "SENSITIVE",
                    "role": None,
                }
            ]
        )
    )
    assert plain.fingerprint == explicit.fingerprint
    assert plain.fingerprint.startswith("sha256:")
    assert len(plain.fingerprint) == len("sha256:") + 64
    assert contract_of(contract_dict(version=2)).fingerprint != plain.fingerprint


def test_the_sim_gl_fingerprint_is_frozen() -> None:
    """It is in every leaf entry: a changed value means a new contract version."""
    assert (
        SIM_GL.fingerprint
        == "sha256:0268fb60d518ec890158827fa36ebb8486256b72641d0628d23abe3964f1d4e5"
    )


def two_keys(**changes: object) -> dict[str, object]:
    fields = [
        {"name": "id", "type": "text", "nullable": False},
        {"name": "n", "type": "integer", "nullable": False},
        {"name": "ccy", "type": "text", "nullable": False},
        {"name": "ccy2", "type": "text", "nullable": False},
        {"name": "amt", "type": "amount", "nullable": False, "currency_field": "ccy"},
    ]
    return contract_dict(fields=fields, native_key=["id", "n"]) | changes


def with_field(index: int, **changes: object) -> dict[str, object]:
    data = two_keys()
    fields: list[dict[str, object]] = list(data["fields"])  # type: ignore[call-overload]
    fields[index] = fields[index] | changes
    return data | {"fields": fields}


def reordered() -> dict[str, object]:
    fields: list[object] = list(two_keys()["fields"])  # type: ignore[call-overload]
    return two_keys(fields=[fields[1], fields[0], *fields[2:]])


@pytest.mark.parametrize(
    "changed",
    [
        pytest.param(two_keys(object="other"), id="object"),
        pytest.param(two_keys(version=2), id="version"),
        pytest.param(two_keys(native_key=["n", "id"]), id="native key order"),
        pytest.param(reordered(), id="field order"),
        pytest.param(with_field(3, name="ccy3"), id="name"),
        pytest.param(with_field(1, type="date"), id="type"),
        pytest.param(with_field(2, nullable=True), id="nullable"),
        pytest.param(with_field(4, scale=2), id="scale"),
        pytest.param(with_field(4, currency_field="ccy2"), id="currency_field"),
        pytest.param(with_field(0, pii_class="PUBLIC"), id="pii_class"),
        pytest.param(with_field(0, role="account"), id="role"),
    ],
)
def test_every_attribute_changes_the_fingerprint(changed: dict[str, object]) -> None:
    assert contract_of(changed).fingerprint != contract_of(two_keys()).fingerprint


ID: dict[str, object] = {"name": "id", "type": "text", "nullable": False}
CCY: dict[str, object] = {"name": "ccy", "type": "text", "nullable": False}


def money(**changes: object) -> dict[str, object]:
    return {"name": "amt", "type": "amount", "nullable": False, "currency_field": "ccy"} | changes


@pytest.mark.parametrize(
    "changes",
    [
        {"fields": [ID, ID]},
        {"fields": []},
        {"native_key": []},
        {"native_key": ["id", "id"]},
        {"native_key": ["absent"]},
        {"fields": [ID | {"nullable": True}]},
        {"object": "a/b"},
        {"version": 0},
        {"extra": 1},
        {"fields": [ID | {"name": "a b"}]},
        {"fields": [ID | {"scale": 2}]},
        {"fields": [ID | {"currency_field": "id"}]},
        {"fields": [ID, money(currency_field=None)]},
        {"fields": [ID, money(currency_field="absent")]},
        {"fields": [ID, money(currency_field="amt")]},
        {"fields": [ID, CCY, money(scale=39)]},
        {"fields": [ID, CCY, money(), ID | {"name": "amt__scale"}]},
    ],
)
def test_bad_contracts_are_refused(changes: dict[str, object]) -> None:
    contract_of(contract_dict(fields=[ID, CCY, money(scale=38)]))  # the base is good
    with pytest.raises(ValueError, match="validation error"):
        contract_of(contract_dict(**changes))


@pytest.mark.parametrize(
    "text",
    [
        "object: [",
        "- a list",
        "object: things\nversion: '1'\nnative_key: [id]\n"
        "fields: [{name: id, type: text, nullable: false}]\n",
        "object: things\nversion: 1.0\nnative_key: [id]\n"
        "fields: [{name: id, type: text, nullable: false}]\n",
        "object: things\nversion: 1\nnative_key: [id]\nfingerprint: sha256:00\n"
        "fields: [{name: id, type: text, nullable: false}]\n",
    ],
)
def test_load_refuses_bad_files(tmp_path: Path, text: str) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ContractError, match=r"bad\.yaml"):
        load_contract(path, SCHEMA_PATH)


# ------------------------------------------------------------------------------ decoding


def test_a_good_record_decodes_to_typed_values() -> None:
    result = decode(record())
    assert result.rejects == ()
    assert result.rows.schema.equals(arrow_schema(SIM_GL))
    [row] = result.rows.to_pylist()
    assert row["line_no"] == 1
    assert (row["amount"], row["amount__scale"]) == (Decimal(-110), 2)
    assert row["posting_date"] == date(2026, 11, 30)
    assert row["_lp_offset"] == 0
    assert row["_lp_length"] == len(record())
    assert row["_lp_native_key"] == b"\x01\x00\x00\x00\x03E-1\x01\x00\x00\x00\x011"
    assert row["_lp_missing"] == []


def test_null_empty_zero_missing_distinct() -> None:
    inputs: list[Column] = [None, b"", b"0", MISSING]
    result = decode(*(record(description=value) for value in inputs))
    assert result.rejects == ()
    got = [(row["description"], row["_lp_missing"]) for row in result.rows.to_pylist()]
    assert got == [(None, []), ("", []), ("0", []), (None, ["description"])]


def test_text_is_never_trimmed_or_replaced() -> None:
    result = decode(
        record(description=b"a  "),
        record(description=b"a\r\nb"),
        record(description=b"\xff\xfe"),
    )
    assert result.rows.column("description").to_pylist() == ["a  ", "a\r\nb"]
    assert result.rejects == (Reject(2, ReasonCode.TEXT_NOT_UTF8, "description"),)


@pytest.mark.parametrize(
    ("overrides", "code", "field"),
    [
        ({"account": None}, ReasonCode.NULL_NOT_ALLOWED, "account"),
        ({"account": MISSING}, ReasonCode.FIELD_MISSING, "account"),
        ({"line_no": b"1.0"}, ReasonCode.VALUE_UNPARSEABLE, "line_no"),
        ({"line_no": b"+1"}, ReasonCode.VALUE_UNPARSEABLE, "line_no"),
        ({"line_no": b" 1"}, ReasonCode.VALUE_UNPARSEABLE, "line_no"),
        ({"line_no": b"9223372036854775808"}, ReasonCode.VALUE_UNPARSEABLE, "line_no"),
        ({"line_no": b"9" * 5000}, ReasonCode.VALUE_UNPARSEABLE, "line_no"),
        ({"line_no": b"\xff"}, ReasonCode.VALUE_UNPARSEABLE, "line_no"),
        ({"currency": b"inr"}, ReasonCode.CURRENCY_MALFORMED, "amount"),
        ({"currency": b"\xff"}, ReasonCode.TEXT_NOT_UTF8, "currency"),
        ({"amount": b"1,5"}, ReasonCode.AMOUNT_UNREPRESENTABLE, "amount"),
        ({"amount": b"1" * 39}, ReasonCode.AMOUNT_UNREPRESENTABLE, "amount"),
        ({"amount": b"\xff"}, ReasonCode.AMOUNT_UNREPRESENTABLE, "amount"),
        ({"posting_date": b"2026-02-30"}, ReasonCode.VALUE_UNPARSEABLE, "posting_date"),
        ({"posting_date": b"20261130"}, ReasonCode.VALUE_UNPARSEABLE, "posting_date"),
        ({"posting_date": b"2026-W48-1"}, ReasonCode.VALUE_UNPARSEABLE, "posting_date"),
        ({"posting_date": b"\xff"}, ReasonCode.VALUE_UNPARSEABLE, "posting_date"),
        # The first failing field in contract order is the one named.
        ({"posting_date": b"x", "ledger": None}, ReasonCode.NULL_NOT_ALLOWED, "ledger"),
    ],
)
def test_bad_values_are_rejected_by_field_name(
    overrides: dict[str, Column], code: ReasonCode, field: str
) -> None:
    result = decode(record(**overrides))
    assert result.rows.num_rows == 0
    assert result.rows.schema.equals(arrow_schema(SIM_GL))
    assert result.rejects == (Reject(0, code, field),)
    assert len(result.spans) == 1


def test_integer_limits_and_leading_zeros() -> None:
    result = decode(
        record(line_no=b"-9223372036854775808"),
        record(line_no=b"9223372036854775807"),
        record(line_no=b"007"),
    )
    assert result.rows.column("line_no").to_pylist() == [-(2**63), 2**63 - 1, 7]


def test_nullable_amount_and_currency_after_amount() -> None:
    contract = contract_of(
        contract_dict(
            fields=[
                ID,
                money(nullable=True, scale=2),
                {"name": "ccy", "type": "text", "nullable": True},
            ]
        )
    )
    chunk = (
        encode_frame([b"1", None, None])
        + encode_frame([b"2", b"5", None])
        + encode_frame([b"3", b"5", b"\xff"])
        + encode_frame([b"4", b"5", b"INR"])
    )
    result = REFERENCE.decode(chunk, contract)
    assert [(r["amt"], r["amt__scale"]) for r in result.rows.to_pylist()] == [
        (None, None),
        (Decimal(500), 2),
    ]
    assert result.rejects == (
        Reject(1, ReasonCode.CURRENCY_MALFORMED, "amt"),
        Reject(2, ReasonCode.CURRENCY_MALFORMED, "amt"),
    )


def test_bad_record_is_rejected_and_neighbours_survive() -> None:
    result = decode(
        record(entry_id=b"E-1"),
        encode_frame([b"short"]),
        record(entry_id=b"E-3"),
        record(amount=b"x"),
        record(entry_id=b"E-5"),
    )
    assert result.rows.column("entry_id").to_pylist() == ["E-1", "E-3", "E-5"]
    assert result.rejects == (
        Reject(1, ReasonCode.COLUMN_COUNT_MISMATCH, None),
        Reject(3, ReasonCode.AMOUNT_UNREPRESENTABLE, "amount"),
    )
    assert result.spans[1].native_key == b""
    assert result.spans[3].native_key != b""


def test_a_malformed_frame_keeps_earlier_records() -> None:
    chunk = record() + b"\x00\x00\x00\x09junk" + record()
    result = REFERENCE.decode(chunk, SIM_GL)
    assert result.rows.num_rows == 1
    assert result.rejects == (Reject(1, ReasonCode.FRAME_MALFORMED, None),)
    assert [(s.offset, s.length) for s in result.spans] == [
        (0, len(record())),
        (len(record()), len(chunk) - len(record())),
    ]
    assert result.spans[1].native_key == b""


def test_an_empty_chunk_has_no_rows_or_spans() -> None:
    result = decode()
    assert (result.rows.num_rows, result.spans, result.rejects) == (0, (), ())
    assert result.rows.schema.equals(arrow_schema(SIM_GL))


def test_an_oversize_chunk_is_refused() -> None:
    chunk = bytes(MAX_CHUNK_BYTES + 1)
    for core in (REFERENCE, ProcessRecordCore()):
        call = lambda core=core: core.decode(chunk, SIM_GL)  # noqa: E731
        assert code_of(call) is ReasonCode.DECODER_OVERSIZE


def test_duckdb_reads_amounts_as_decimal(tmp_path: Path) -> None:
    widest = "9" * 38
    result = decode(record(amount=widest.encode()), record(amount=f"-{widest}".encode()))
    path = tmp_path / "rows.parquet"
    pq.write_table(result.rows, path)
    with duckdb.connect() as db:
        got = db.execute(
            "SELECT typeof(amount), amount FROM read_parquet(?) ORDER BY _lp_offset", [str(path)]
        ).fetchall()
    assert got == [
        ("DECIMAL(38,0)", Decimal(widest)),
        ("DECIMAL(38,0)", Decimal(f"-{widest}")),
    ]


# ------------------------------------------------------------------------------ commit

K_BATCH = bytes(range(32))


@pytest.mark.parametrize("core", [REFERENCE, ProcessRecordCore()], ids=["reference", "process"])
def test_commit_covers_every_span_including_rejected_ones(core: RecordCore) -> None:
    chunk = record() + record(amount=b"x") + b"junk"
    result = REFERENCE.decode(chunk, SIM_GL)
    entries = core.commit(chunk, result.spans, K_BATCH, 7, SIM_GL.fingerprint)
    assert entries == [
        leaf_entry(
            record_salt(K_BATCH, 7 + j),
            7 + j,
            span.native_key,
            SIM_GL.fingerprint,
            chunk[span.offset : span.offset + span.length],
        )
        for j, span in enumerate(result.spans)
    ]
    assert len(entries) == 3


def test_commit_refuses_spans_that_do_not_tile() -> None:
    chunk = record() + record()
    spans = REFERENCE.decode(chunk, SIM_GL).spans
    call = lambda: REFERENCE.commit(chunk, spans[:1], K_BATCH, 0, SIM_GL.fingerprint)  # noqa: E731
    assert code_of(call) is ReasonCode.SPANS_DO_NOT_TILE


# ------------------------------------------------------------------------------ protocol


def test_messages_are_length_prefixed_and_bounded() -> None:
    stream = io.BytesIO()
    write_message(stream, b"abc")
    assert stream.getvalue() == b"\x00\x00\x00\x03abc"
    assert read_message(io.BytesIO(stream.getvalue()), 3) == b"abc"
    for data, bound in ((b"\x00\x00", 9), (stream.getvalue(), 2), (b"\x00\x00\x00\x04abc", 9)):
        call = lambda data=data, bound=bound: read_message(io.BytesIO(data), bound)  # noqa: E731
        assert code_of(call) is ReasonCode.DECODER_PROTOCOL


def test_a_reply_survives_the_round_trip() -> None:
    result = decode(record(), record(amount=b"x"), b"junk")
    data = encode_reply(result)
    back = decode_reply(data, max_header_bytes=len(data), max_records=3)
    assert back.rows.equals(result.rows)
    assert (back.spans, back.rejects) == (result.spans, result.rejects)


# ------------------------------------------------------------------------------ worker


def serve(request: bytes, argv: list[str], limit: Callable[[int], bool]) -> tuple[int, bytes]:
    out = io.BytesIO()
    status = worker.run(argv, io.BytesIO(request), out, limit)
    return status, out.getvalue()


ARGV = ["--max-rss-bytes", "1000"]


def test_worker_applies_the_limit_before_reading_input() -> None:
    chunk = record()
    stdin = io.BytesIO(encode_request(chunk, SIM_GL))
    seen: list[tuple[int, int]] = []

    def limit(size: int) -> bool:
        seen.append((size, stdin.tell()))
        return True

    out = io.BytesIO()
    assert worker.run(ARGV, stdin, out, limit) == 0
    assert seen == [(1000, 0)]
    got = decode_reply(out.getvalue(), max_header_bytes=len(out.getvalue()), max_records=1)
    assert got.rows.equals(REFERENCE.decode(chunk, SIM_GL).rows)


def test_worker_exit_codes() -> None:
    request = encode_request(record(), SIM_GL)

    def exhausted(size: int) -> bool:
        raise MemoryError

    assert serve(request, ARGV, lambda size: False) == (worker.EXIT_NO_LIMIT, b"")
    assert serve(request, ARGV, exhausted) == (worker.EXIT_MEMORY, b"")
    assert serve(request, [], lambda size: True) == (worker.EXIT_NO_LIMIT, b"")
    assert serve(request, ["--max-rss-bytes", "x"], lambda size: True)[0] == worker.EXIT_NO_LIMIT
    assert serve(request, ["--max-rss-bytes", "0"], lambda size: True)[0] == worker.EXIT_NO_LIMIT
    for bad in (b"", b"\x00\x00\x00\x02{}\x00\x00\x00\x00", request[:-1]):
        assert serve(bad, ARGV, lambda size: True) == (worker.EXIT_BAD_REQUEST, b"")


# ------------------------------------------------------------------------------ the child


def fake_core(mode: str, path: Path | None = None, **limits: int) -> ProcessRecordCore:
    """A short timeout, so a stall fails fast."""
    argv = [sys.executable, "-I", str(FAKE), mode, *([str(path)] if path else [])]
    return ProcessRecordCore(argv=argv, **{"timeout_s": 10} | limits)


def test_the_real_worker_matches_the_reference_core() -> None:
    chunk = record() + record(amount=b"x") + record(description=MISSING) + b"junk"
    expected = REFERENCE.decode(chunk, SIM_GL)
    got = ProcessRecordCore(timeout_s=30).decode(chunk, SIM_GL)
    assert got.rows.equals(expected.rows)
    assert (got.spans, got.rejects) == (expected.spans, expected.rejects)


def test_worker_crash_timeout_and_oversize_give_reason_codes() -> None:
    chunk = record()

    def code(core: ProcessRecordCore) -> ReasonCode:
        return code_of(lambda: core.decode(chunk, SIM_GL))

    assert code(fake_core("exit=3")) is ReasonCode.DECODER_CRASHED
    assert code(fake_core(f"exit={worker.EXIT_NO_LIMIT}")) is ReasonCode.DECODER_CRASHED
    assert code(fake_core(f"exit={worker.EXIT_MEMORY}")) is ReasonCode.DECODER_OVERSIZE
    assert code(fake_core("sleep", timeout_s=1)) is ReasonCode.DECODER_TIMEOUT
    assert code(fake_core("linger", timeout_s=1)) is ReasonCode.DECODER_TIMEOUT
    assert code(fake_core("flood", max_output_bytes=100_000)) is ReasonCode.DECODER_OVERSIZE
    missing = ProcessRecordCore(argv=[str(FAKE.with_name("no-such-program"))])
    assert code(missing) is ReasonCode.DECODER_CRASHED


def test_an_aborted_child_is_a_crash() -> None:
    core = fake_core("abort")
    assert code_of(lambda: core.decode(record(), SIM_GL)) is ReasonCode.DECODER_CRASHED


_HEADROOM = 32 * 1024 * 1024  # room for the request header, none for a 64 MiB chunk


def tight_limit() -> int:
    """A limit the worker starts under but cannot read the largest chunk under.

    Windows limits committed memory, and 64 MiB is such a limit. Linux limits address space,
    of which the imports alone map more, so the limit is set above the worker's own baseline.
    """
    if os.name == "nt":
        return MAX_CHUNK_BYTES
    code = (
        "import pathlib, re, ledgerproof.ingestion.decode.worker\n"
        "status = pathlib.Path('/proc/self/status').read_text()\n"
        "print(re.search(r'VmSize:\\s+([0-9]+) kB', status)[1])"
    )
    measured = subprocess.run(
        [sys.executable, "-I", "-c", code], env={}, capture_output=True, check=True, timeout=30
    )
    return int(measured.stdout) * 1024 + _HEADROOM


def test_the_real_worker_is_held_to_its_memory_limit() -> None:
    """The same chunk decodes under the default limit, and is too large under a tight one."""
    chunk = bytes(MAX_CHUNK_BYTES)
    assert len(ProcessRecordCore(timeout_s=30).decode(chunk, SIM_GL).rejects) == 1
    core = ProcessRecordCore(max_rss_bytes=tight_limit(), timeout_s=30)
    assert code_of(lambda: core.decode(chunk, SIM_GL)) is ReasonCode.DECODER_OVERSIZE


def test_one_deadline_covers_the_whole_exchange(monkeypatch: pytest.MonkeyPatch) -> None:
    """The child takes 3 s to close stdout; the wait for its exit gets only what is left."""
    waits: list[float] = []

    class Recording(subprocess.Popen[bytes]):
        def wait(self, timeout: float | None = None) -> int:
            waits.append(-1 if timeout is None else timeout)
            return super().wait(timeout)

    monkeypatch.setattr(subprocess, "Popen", Recording)
    core = fake_core("late-linger", timeout_s=6)
    started = time.monotonic()
    assert code_of(lambda: core.decode(record(), SIM_GL)) is ReasonCode.DECODER_TIMEOUT
    assert time.monotonic() - started < 6 + client._REAP_SECONDS
    assert 0 <= waits[0] <= 3  # a second full wait would be given 6


@pytest.mark.parametrize("failing", [1, 2], ids=["sender", "receiver"])
def test_a_thread_that_cannot_start_is_a_typed_crash(
    monkeypatch: pytest.MonkeyPatch, failing: int
) -> None:
    """Both pipes are still closed: an open one would fail the run with a ResourceWarning."""
    started: list[threading.Thread] = []
    children: list[subprocess.Popen[bytes]] = []

    class Exhausted(threading.Thread):
        def start(self) -> None:
            started.append(self)
            if len(started) == failing:
                msg = "can't start new thread"
                raise RuntimeError(msg)
            super().start()

    class Kept(subprocess.Popen[bytes]):
        def wait(self, timeout: float | None = None) -> int:
            children.append(self)
            return super().wait(timeout)

    monkeypatch.setattr(threading, "Thread", Exhausted)
    monkeypatch.setattr(subprocess, "Popen", Kept)
    core = fake_core("exit=0")
    assert code_of(lambda: core.decode(record(), SIM_GL)) is ReasonCode.DECODER_CRASHED
    child = children[0]
    assert child.stdin is not None
    assert child.stdout is not None
    assert child.stdin.closed
    assert child.stdout.closed


class _Held:
    """A stdout that gives no end-of-file until released: a pipe some other process holds."""

    def __init__(self, real: IO[bytes]) -> None:
        self.real = real
        self.release = threading.Event()
        self.ended = threading.Event()
        self.closed_by_parent = False

    def read(self, size: int) -> bytes:
        self.release.wait(30)
        data = self.real.read(size)
        if not data:
            self.ended.set()
        return data

    def close(self) -> None:
        self.closed_by_parent = True


def test_a_reader_that_outlives_the_reap_is_recorded(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    held: list[_Held] = []

    class Stuck(subprocess.Popen[bytes]):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            assert self.stdout is not None
            held.append(_Held(self.stdout))
            self.stdout = held[0]  # type: ignore[assignment]  # a stand-in pipe

    monkeypatch.setattr(subprocess, "Popen", Stuck)
    monkeypatch.setattr(client, "_REAP_SECONDS", 1)
    core = fake_core("exit=0", timeout_s=1)
    try:
        with caplog.at_level(logging.WARNING, logger=client.__name__):
            code = code_of(lambda: core.decode(record(entry_id=b"SENTINEL"), SIM_GL))
        assert code is ReasonCode.DECODER_TIMEOUT
        assert not held[0].closed_by_parent  # closing under a read would block
        [event] = caplog.records
        assert re.fullmatch(
            r"DECODER_TIMEOUT decoder_reader_outlived_reap object=journal_lines pid=[0-9]+",
            event.getMessage(),
        )
    finally:
        held[0].release.set()
        assert held[0].ended.wait(30)
        held[0].real.close()


class _Unreapable(subprocess.Popen[bytes]):
    """An operating system that does not report the child's exit in time."""

    def wait(self, timeout: float | None = None) -> int:
        super().wait(timeout=30)
        raise subprocess.TimeoutExpired("child", timeout or 0)


def test_a_child_that_cannot_be_reaped_is_a_typed_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "Popen", _Unreapable)
    core = fake_core("exit=3")
    assert code_of(lambda: core.decode(record(), SIM_GL)) is ReasonCode.DECODER_TIMEOUT


def test_the_real_worker_exits_if_it_cannot_limit_itself() -> None:
    core = ProcessRecordCore(max_rss_bytes=0, timeout_s=30)
    assert code_of(lambda: core.decode(record(), SIM_GL)) is ReasonCode.DECODER_CRASHED


def test_worker_environment_has_no_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LP_TEST_SENTINEL", "synthetic")
    seen_path = tmp_path / "seen.json"
    core = fake_core("environment", seen_path)
    held = os.open(tmp_path / "held", os.O_CREAT | os.O_RDONLY)
    os.set_inheritable(held, True)  # the child must not get it even so
    try:
        assert code_of(lambda: core.decode(record(), SIM_GL)) is ReasonCode.DECODER_CRASHED
    finally:
        os.close(held)
    seen = json.loads(seen_path.read_text(encoding="utf-8"))
    # The parent passes nothing. CPython on Linux sets LC_CTYPE itself in a C locale.
    assert set(seen["environment"]) <= {"LC_CTYPE"}
    assert seen["descriptors"] == (None if os.name == "nt" else [0, 1, 2])


# ------------------------------------------------------------------------------ lies


def reply(tmp_path: Path, data: bytes) -> ProcessRecordCore:
    path = tmp_path / "reply.bin"
    path.write_bytes(data)
    return fake_core("reply", path)


CHUNK = record(entry_id=b"E-1") + record(entry_id=b"E-2") + record(amount=b"x")
HONEST = REFERENCE.decode(CHUNK, SIM_GL)
FIRST, SECOND, THIRD = HONEST.spans


def with_column(name: str, values: list[object]) -> pa.Table:
    index = HONEST.rows.schema.get_field_index(name)
    field = HONEST.rows.schema.field(index)
    return HONEST.rows.set_column(index, field, pa.array(values, field.type))


def lie(**changes: object) -> DecodeResult:
    return dataclasses.replace(HONEST, **changes)  # type: ignore[arg-type]  # test helper


def longer(span: object, by: int) -> object:
    return dataclasses.replace(span, length=span.length + by)  # type: ignore[type-var, attr-defined]


@pytest.mark.parametrize(
    "result",
    [
        pytest.param(lie(spans=(FIRST, longer(SECOND, -1), THIRD)), id="gap"),
        pytest.param(lie(spans=(FIRST, longer(SECOND, 1), THIRD)), id="overlap"),
        pytest.param(lie(spans=(FIRST, SECOND)), id="bytes hidden"),
    ],
)
def test_spans_must_tile_the_chunk(tmp_path: Path, result: DecodeResult) -> None:
    core = reply(tmp_path, encode_reply(result))
    assert code_of(lambda: core.decode(CHUNK, SIM_GL)) is ReasonCode.SPANS_DO_NOT_TILE


def merged() -> DecodeResult:
    """Tiles the chunk, but passes two records off as one."""
    both = dataclasses.replace(FIRST, length=FIRST.length + SECOND.length)
    rows = HONEST.rows.slice(0, 1)
    index = rows.schema.get_field_index("_lp_length")
    rows = rows.set_column(index, rows.schema.field(index), pa.array([both.length], pa.int64()))
    return lie(rows=rows, spans=(both, THIRD), rejects=(Reject(1, ReasonCode.FIELD_MISSING, None),))


def wrong_schema(change: Callable[[pa.Table], pa.Table]) -> DecodeResult:
    return lie(rows=change(HONEST.rows))


ON_THE_THIRD = Reject(2, ReasonCode.AMOUNT_UNREPRESENTABLE, "amount")
KEYS = [FIRST.native_key, SECOND.native_key]


@pytest.mark.parametrize(
    "result",
    [
        pytest.param(merged(), id="records merged"),
        pytest.param(
            lie(spans=(dataclasses.replace(FIRST, native_key=b"\x00"), SECOND, THIRD)),
            id="native key",
        ),
        pytest.param(lie(rejects=()), id="record unaccounted for"),
        # One row and two rejects add up to three records, but two name the same one.
        pytest.param(
            lie(rows=HONEST.rows.slice(0, 1), rejects=(ON_THE_THIRD, ON_THE_THIRD)),
            id="rejected twice",
        ),
        pytest.param(lie(rows=HONEST.rows.slice(0, 1), rejects=(ON_THE_THIRD,)), id="row dropped"),
        pytest.param(
            lie(rejects=(Reject(0, ReasonCode.FIELD_MISSING, None),)), id="row and reject"
        ),
        pytest.param(lie(rejects=(Reject(3, ReasonCode.FIELD_MISSING, None),)), id="index past"),
        pytest.param(lie(rejects=(Reject(-1, ReasonCode.FIELD_MISSING, None),)), id="index below"),
        pytest.param(
            lie(rejects=(Reject(2, ReasonCode.FIELD_MISSING, "nope"),)), id="unknown field"
        ),
        pytest.param(lie(rows=with_column("_lp_offset", [0, 1])), id="row offset"),
        pytest.param(lie(rows=with_column("_lp_offset", [0, 0])), id="span used twice"),
        pytest.param(lie(rows=with_column("_lp_length", [FIRST.length, None])), id="row length"),
        pytest.param(lie(rows=with_column("_lp_native_key", [KEYS[1], KEYS[0]])), id="row key"),
        pytest.param(wrong_schema(lambda t: t.drop_columns(["description"])), id="column dropped"),
        pytest.param(
            wrong_schema(lambda t: t.append_column("extra", pa.array([1, 2]))), id="column added"
        ),
        pytest.param(
            wrong_schema(lambda t: t.replace_schema_metadata({"a": "b"})), id="schema metadata"
        ),
    ],
)
def test_lying_results_are_refused(tmp_path: Path, result: DecodeResult) -> None:
    core = reply(tmp_path, encode_reply(result))
    assert code_of(lambda: core.decode(CHUNK, SIM_GL)) is ReasonCode.DECODER_PROTOCOL


def test_a_row_on_a_malformed_record_is_refused(tmp_path: Path) -> None:
    chunk = record() + b"junk"
    honest = REFERENCE.decode(chunk, SIM_GL)
    rows = honest.rows.to_pylist()[0]
    fake = rows | {"_lp_offset": len(record()), "_lp_length": 4, "_lp_native_key": b""}
    result = dataclasses.replace(
        honest,
        rows=pa.Table.from_pylist([rows, fake], schema=honest.rows.schema),
        rejects=(),
    )
    core = reply(tmp_path, encode_reply(result))
    assert code_of(lambda: core.decode(chunk, SIM_GL)) is ReasonCode.DECODER_PROTOCOL


def test_invalid_row_data_is_refused(tmp_path: Path) -> None:
    """The schema is right, but a string column does not hold UTF-8."""
    index = HONEST.rows.schema.get_field_index("description")
    bad = pa.array([b"\xff", b"\xff"], pa.binary()).view(pa.string())
    rows = HONEST.rows.set_column(index, HONEST.rows.schema.field(index), bad)
    core = reply(tmp_path, encode_reply(lie(rows=rows)))
    assert code_of(lambda: core.decode(CHUNK, SIM_GL)) is ReasonCode.DECODER_PROTOCOL


def messages(header: bytes, body: bytes) -> bytes:
    stream = io.BytesIO()
    write_message(stream, header)
    write_message(stream, body)
    return stream.getvalue()


HONEST_REPLY = encode_reply(HONEST)
HEADER = read_message(io.BytesIO(HONEST_REPLY), len(HONEST_REPLY))
BODY = HONEST_REPLY[len(HEADER) + 8 :]


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"", id="nothing"),
        pytest.param(b"not a reply", id="garbage"),
        pytest.param(HONEST_REPLY + b"x", id="trailing bytes"),
        pytest.param(messages(b"{", BODY), id="not JSON"),
        pytest.param(messages(b"[" * 500, BODY), id="deeply nested"),
        pytest.param(messages(HEADER.replace(b'"ok"', b'"no"'), BODY), id="status"),
        pytest.param(messages(HEADER.replace(b"AMOUNT_", b"AMOUNTX"), BODY), id="unknown code"),
        pytest.param(
            messages(HEADER.replace(b'"native_key":"', b'"native_key":"zz'), BODY), id="hex"
        ),
        pytest.param(messages(HEADER, b"not arrow"), id="not Arrow"),
        pytest.param(messages(HEADER, BODY[: len(BODY) // 2]), id="truncated Arrow"),
    ],
)
def test_unreadable_replies_are_refused(tmp_path: Path, data: bytes) -> None:
    core = reply(tmp_path, data)
    assert code_of(lambda: core.decode(CHUNK, SIM_GL)) is ReasonCode.DECODER_PROTOCOL


def arrow_stream(rows: pa.Table, compression: str | None = None) -> bytes:
    sink = pa.BufferOutputStream()
    options = pa.ipc.IpcWriteOptions(compression=compression)
    with pa.ipc.new_stream(sink, rows.schema, options=options) as writer:
        writer.write_table(rows)
    return bytes(sink.getvalue().to_pybytes())


@pytest.mark.parametrize("compression", ["lz4", "zstd"])
def test_a_compressed_reply_is_refused(tmp_path: Path, compression: str) -> None:
    """Decompression would let a small reply grow far past the output bound."""
    core = reply(tmp_path, messages(HEADER, arrow_stream(HONEST.rows, compression)))
    assert code_of(lambda: core.decode(CHUNK, SIM_GL)) is ReasonCode.DECODER_PROTOCOL


def test_a_dictionary_batch_is_refused(tmp_path: Path) -> None:
    rows = pa.table({"a": pa.array(["x", "x"]).dictionary_encode()})
    core = reply(tmp_path, messages(HEADER, arrow_stream(rows)))
    assert code_of(lambda: core.decode(CHUNK, SIM_GL)) is ReasonCode.DECODER_PROTOCOL


def test_an_honest_replayed_reply_is_accepted(tmp_path: Path) -> None:
    result = reply(tmp_path, HONEST_REPLY).decode(CHUNK, SIM_GL)
    assert result.rows.equals(HONEST.rows)


# ------------------------------------------------------------------------------ bounds


def forged_header(spans: int) -> bytes:
    span = canonical_bytes({"offset": 0, "length": 1, "native_key": ""})
    claimed = b",".join([span] * spans)
    return b'{"rejects":[],"spans":[' + claimed + b'],"status":"ok"}'


def traced(call: Callable[[], object]) -> int:
    """The most memory Python held at once during ``call``."""
    tracemalloc.start()
    try:
        call()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def refused_as(code: ReasonCode, call: Callable[[], object]) -> Callable[[], None]:
    def check() -> None:
        assert code_of(call) is code

    return check


def test_a_reply_claiming_a_million_spans_is_refused_unparsed() -> None:
    """The byte bound is generous here, so only the parent's record count can refuse it."""
    header = forged_header(1_000_000)
    data = messages(header, BODY)

    def parse() -> object:
        return decode_reply(data, max_header_bytes=len(header), max_records=3)

    assert traced(refused_as(ReasonCode.DECODER_PROTOCOL, parse)) < 1024 * 1024


def test_a_forged_header_inside_the_byte_bound_is_refused_unparsed(tmp_path: Path) -> None:
    """100,000 six-byte records, and as many minimal spans as their byte bound has room for."""
    chunk = encode_frame([]) * 100_000
    held: list[object] = []

    def frame() -> None:
        found = split_records(chunk, len(SIM_GL.fields), SIM_GL.key_positions)
        held.append(tuple(span for span, _ in found))

    framing = traced(frame)
    header_cap, _ = client._reply_bounds(len(chunk), held.pop(), SIM_GL)  # type: ignore[arg-type]
    header = forged_header((header_cap - 64) // 42)
    assert header_cap * 0.9 < len(header) <= header_cap
    core = reply(tmp_path, messages(header, BODY))
    peak = traced(refused_as(ReasonCode.DECODER_PROTOCOL, lambda: core.decode(chunk, SIM_GL)))
    # The reply's bytes are held once, and nothing is built from them. Parsing costs 14 times.
    assert peak < framing + 3 * len(header)


def listing(member: bytes, item: bytes, count: int) -> bytes:
    lists = {b"spans": b"", b"rejects": b""} | {member: b",".join([item] * count)}
    return b'{"rejects":[%s],"spans":[%s],"status":"ok"}' % (lists[b"rejects"], lists[b"spans"])


ONE_REJECT = b'{"code":"FIELD_MISSING","field":null,"index":0}'
ESCAPED = b'{"\\u006fffset":0,"length":1,"native_key":""}'


@pytest.mark.parametrize(
    "header",
    [
        pytest.param(listing(b"spans", b'{"length":1,"native_key":"","offset":0}', 4), id="spans"),
        pytest.param(listing(b"rejects", ONE_REJECT, 4), id="rejects"),
        pytest.param(listing(b"rejects", b"null", 21), id="bare values"),
        pytest.param(listing(b"spans", b"{}", 7), id="empty objects"),
        pytest.param(listing(b"spans", b"[]", 1), id="nested lists"),
        pytest.param(listing(b"spans", ESCAPED, 1), id="escaped keys"),
    ],
)
def test_a_header_with_more_items_than_records_is_not_parsed(
    monkeypatch: pytest.MonkeyPatch, header: bytes
) -> None:
    """Three records allow three spans and three rejects, whatever shape the excess has."""

    def parsed(*args: object, **kwargs: object) -> object:
        msg = "the header reached the parser"
        raise AssertionError(msg)

    monkeypatch.setattr(protocol._Reply, "model_validate_json", parsed)
    data = messages(header, BODY)
    call = lambda: decode_reply(data, max_header_bytes=len(header), max_records=3)  # noqa: E731
    assert code_of(call) is ReasonCode.DECODER_PROTOCOL


def test_a_header_larger_than_the_chunk_allows_is_refused_unparsed(tmp_path: Path) -> None:
    """Inside the reply's byte bound, but far more spans than the chunk has records."""
    header = forged_header(1000)
    data = messages(header, BODY)
    call = lambda: decode_reply(data, max_header_bytes=len(header) - 1, max_records=1000)  # noqa: E731
    assert code_of(call) is ReasonCode.DECODER_PROTOCOL
    core = reply(tmp_path, data)
    assert code_of(lambda: core.decode(CHUNK, SIM_GL)) is ReasonCode.DECODER_PROTOCOL


def test_a_reply_of_many_record_batches_is_refused(tmp_path: Path) -> None:
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, HONEST.rows.schema) as writer:
        writer.write_table(HONEST.rows, max_chunksize=1)
    core = reply(tmp_path, messages(HEADER, sink.getvalue().to_pybytes()))
    assert code_of(lambda: core.decode(CHUNK, SIM_GL)) is ReasonCode.DECODER_PROTOCOL


LONG = [f"{'f' * 60}{n:03}" for n in range(40)]


def wide_contract() -> SourceContract:
    fields = [ID, *({"name": name, "type": "text", "nullable": True} for name in LONG)]
    return contract_of(contract_dict(fields=fields))


@pytest.mark.parametrize(
    ("contract", "chunk"),
    [
        pytest.param(SIM_GL, b"", id="empty"),
        pytest.param(SIM_GL, record() * 500, id="rows"),
        pytest.param(SIM_GL, encode_frame([]) * 500, id="rejects"),
        # The most a reply can grow: every long field name repeated for every small record.
        pytest.param(wide_contract(), encode_frame([b"1", *[MISSING] * 40]) * 500, id="missing"),
        pytest.param(wide_contract(), encode_frame([b"1", *[b""] * 40]) * 500, id="empty values"),
    ],
)
def test_honest_replies_fit_the_bound(
    tmp_path: Path, contract: SourceContract, chunk: bytes
) -> None:
    expected = REFERENCE.decode(chunk, contract)
    got = reply(tmp_path, encode_reply(expected)).decode(chunk, contract)
    assert got.rows.equals(expected.rows)
    assert got.rejects == expected.rejects


# ------------------------------------------------------------------------------ reprs


def test_reprs_hold_no_values() -> None:
    sentinel = "SENTINELVALUE"
    chunk = record(entry_id=sentinel.encode(), description=sentinel.encode(), amount=b"987654321")
    result = decode(chunk, record(amount=b"x"))
    [frame, _] = iter_frames(chunk + record())
    shown = [repr(frame), repr(result.spans[0]), repr(result), str(result)]
    for text in shown:
        assert sentinel not in text
        assert "987654321" not in text
    assert shown[0] == f"Frame(offset=0, length={len(chunk)}, columns=11)"
    key_bytes = len(result.spans[0].native_key)
    assert shown[1] == f"RecordSpan(offset=0, length={len(chunk)}, key_bytes={key_bytes})"
    assert shown[2] == "DecodeResult(rows=1, spans=2, rejects=['AMOUNT_UNREPRESENTABLE'])"
