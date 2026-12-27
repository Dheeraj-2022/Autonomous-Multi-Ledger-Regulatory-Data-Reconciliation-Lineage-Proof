"""The source contract, the reference decoder and the parent's distrust of the decoder child."""

from __future__ import annotations

import dataclasses
import functools
import io
import json
import logging
import os
import re
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import IO, Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from ledgerproof.ingestion.contract.model import ContractError, SourceContract, load_contract
from ledgerproof.ingestion.decode import client, protocol, worker
from ledgerproof.ingestion.decode.client import ProcessRecordCore
from ledgerproof.ingestion.decode.frames import (
    MAX_CHUNK_BYTES,
    MISSING,
    Missing,
    encode_frame,
    iter_frames,
)
from ledgerproof.ingestion.decode.protocol import (
    DecodeResult,
    RecordCore,
    Reject,
    decode_reply,
    encode_reply,
    encode_request,
    encode_spans,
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
NAMES = tuple(field.name for field in SIM_GL.fields)
MEASURE = Path(__file__).with_name("ing_peak_memory.py")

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


def read_back(data: bytes, chunk: bytes, contract: SourceContract = SIM_GL) -> DecodeResult:
    """``data`` read as the reply to ``chunk``, as the parent reads it."""
    return decode_reply(data, client.expect_reply(chunk, contract))


@pytest.mark.parametrize(
    "chunk",
    [
        pytest.param(record() + record(amount=b"x") + b"junk", id="rows and rejects"),
        pytest.param(record(amount=b"x"), id="no rows"),
        pytest.param(b"", id="empty"),
    ],
)
def test_a_reply_survives_the_round_trip(chunk: bytes) -> None:
    result = REFERENCE.decode(chunk, SIM_GL)
    back = read_back(encode_reply(result, NAMES), chunk)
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
    expected = REFERENCE.decode(chunk, SIM_GL)
    got = read_back(out.getvalue(), chunk)
    assert got.rows.equals(expected.rows)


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
    # A second full wait would be given 6. If end-of-file never came (a stall, or a child that
    # took over 3 s to start), there is no exit wait, only the reap's.
    assert all(0 <= wait <= 3 or wait == client._REAP_SECONDS for wait in waits)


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
    core = reply(tmp_path, encode_reply(result, NAMES))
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
    core = reply(tmp_path, encode_reply(result, NAMES))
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
    core = reply(tmp_path, encode_reply(result, NAMES))
    assert code_of(lambda: core.decode(chunk, SIM_GL)) is ReasonCode.DECODER_PROTOCOL


def test_invalid_row_data_is_refused(tmp_path: Path) -> None:
    """The schema is right, but a string column does not hold UTF-8."""
    index = HONEST.rows.schema.get_field_index("description")
    bad = pa.array([b"\xff", b"\xff"], pa.binary()).view(pa.string())
    rows = HONEST.rows.set_column(index, HONEST.rows.schema.field(index), bad)
    core = reply(tmp_path, encode_reply(lie(rows=rows), NAMES))
    assert code_of(lambda: core.decode(CHUNK, SIM_GL)) is ReasonCode.DECODER_PROTOCOL


def messages(spans: bytes, rejects: bytes, rows: bytes) -> bytes:
    stream = io.BytesIO()
    for message in (spans, rejects, rows):
        write_message(stream, message)
    return stream.getvalue()


def parts(data: bytes) -> list[bytes]:
    """A reply's three messages: spans, rejects and rows."""
    stream = io.BytesIO(data)
    return [read_message(stream, len(data)) for _ in range(3)]


HONEST_REPLY = encode_reply(HONEST, NAMES)
SPANS, REJECTS, BODY = parts(HONEST_REPLY)


def reject(index: int, code: int, field: int) -> bytes:
    """One reject as it travels: u32 span index, u8 code, u16 field (0 is none)."""
    return index.to_bytes(4, "big") + bytes([code]) + field.to_bytes(2, "big")


def arrow_stream(rows: pa.Table, compression: str | None = None) -> bytes:
    sink = pa.BufferOutputStream()
    options = pa.ipc.IpcWriteOptions(compression=compression)
    with pa.ipc.new_stream(sink, rows.schema, options=options) as writer:
        writer.write_table(rows)
    return bytes(sink.getvalue().to_pybytes())


def arrow_messages(stream: bytes) -> list[bytes]:
    """The stream's messages, each with its framing; the end marker is left out."""
    found = pa.ipc.MessageReader.open_stream(pa.py_buffer(stream))
    return [message.serialize().to_pybytes() for message in found]


END = b"\xff\xff\xff\xff" + bytes(4)
SCHEMA_MESSAGE, BATCH = arrow_messages(BODY)
DICTIONARY = arrow_messages(arrow_stream(pa.table({"a": pa.array(["x"]).dictionary_encode()})))[1]


def padded(message: bytes, by: int) -> bytes:
    """``message`` with ``by`` zero bytes added to its metadata, which still reads the same."""
    size = int.from_bytes(message[4:8], "little")
    head = message[:4] + (size + by).to_bytes(4, "little") + message[8 : 8 + size]
    return head + bytes(by) + message[8 + size :]


def test_the_rows_start_with_the_parents_own_schema_message() -> None:
    """The child writes the schema the way the parent does, so honest replies match."""
    assert BODY == SCHEMA_MESSAGE + BATCH + END
    assert arrow_schema(SIM_GL).serialize().to_pybytes() == SCHEMA_MESSAGE
    wide = REFERENCE.decode(encode_frame([b"1", *[b""] * 40]), wide_contract())
    rows = parts(encode_reply(wide, ["id", *LONG]))[2]
    assert rows.startswith(arrow_schema(wide_contract()).serialize().to_pybytes())


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"", id="nothing"),
        pytest.param(b"not a reply", id="garbage"),
        pytest.param(HONEST_REPLY + b"x", id="trailing bytes"),
        pytest.param(HONEST_REPLY[:6], id="cut inside the spans"),
        pytest.param(messages(SPANS, REJECTS[:-1], BODY), id="part of a reject"),
        pytest.param(messages(SPANS, reject(2, 200, 0), BODY), id="unknown code"),
        pytest.param(messages(SPANS, reject(2, 0, 12), BODY), id="unknown field"),
        pytest.param(messages(SPANS, reject(2**32 - 1, 0, 0), BODY), id="index past"),
        pytest.param(messages(SPANS, REJECTS, b"not arrow"), id="not Arrow"),
        pytest.param(messages(SPANS, REJECTS, BODY[: len(BODY) // 2]), id="truncated Arrow"),
        pytest.param(messages(SPANS + b"x", REJECTS, BODY), id="part of a span"),
        pytest.param(messages(SPANS[:-1], REJECTS, BODY), id="key past the spans"),
        pytest.param(messages(SPANS, REJECTS, SCHEMA_MESSAGE + END), id="no batch"),
        # The pre-1.0 framing, which pyarrow still reads: no continuation marker.
        pytest.param(
            messages(SPANS, REJECTS, SCHEMA_MESSAGE + BATCH[4:] + END), id="legacy batch framing"
        ),
        pytest.param(messages(SPANS, REJECTS, SCHEMA_MESSAGE + BATCH), id="no end of stream"),
        pytest.param(messages(SPANS, REJECTS, BODY + END), id="bytes after the end"),
        pytest.param(
            messages(SPANS, REJECTS, SCHEMA_MESSAGE + BATCH + BATCH + END), id="two batches"
        ),
        pytest.param(
            messages(SPANS, REJECTS, SCHEMA_MESSAGE + SCHEMA_MESSAGE + BATCH + END),
            id="a second schema",
        ),
        pytest.param(
            messages(SPANS, REJECTS, SCHEMA_MESSAGE + DICTIONARY + BATCH + END),
            id="a dictionary batch",
        ),
        # Read the same by pyarrow, but longer than any honest batch's metadata.
        pytest.param(
            messages(SPANS, REJECTS, SCHEMA_MESSAGE + padded(BATCH, 8) + END),
            id="batch metadata past the bound",
        ),
    ],
)
def test_unreadable_replies_are_refused(tmp_path: Path, data: bytes) -> None:
    core = reply(tmp_path, data)
    assert code_of(lambda: core.decode(CHUNK, SIM_GL)) is ReasonCode.DECODER_PROTOCOL


def test_padded_batch_metadata_is_read_the_same() -> None:
    """So the case above is refused by the bound alone."""
    plain, wider = (
        pa.ipc.read_record_batch(pa.ipc.read_message(pa.py_buffer(m)), HONEST.rows.schema)
        for m in (BATCH, padded(BATCH, 8))
    )
    assert wider.equals(plain)


@pytest.mark.parametrize("compression", ["lz4", "zstd"])
def test_a_compressed_reply_is_refused(tmp_path: Path, compression: str) -> None:
    """Decompression would let a small reply grow far past the output bound."""
    core = reply(tmp_path, messages(SPANS, REJECTS, arrow_stream(HONEST.rows, compression)))
    assert code_of(lambda: core.decode(CHUNK, SIM_GL)) is ReasonCode.DECODER_PROTOCOL


def test_a_dictionary_batch_is_refused(tmp_path: Path) -> None:
    rows = pa.table({"a": pa.array(["x", "x"]).dictionary_encode()})
    core = reply(tmp_path, messages(SPANS, REJECTS, arrow_stream(rows)))
    assert code_of(lambda: core.decode(CHUNK, SIM_GL)) is ReasonCode.DECODER_PROTOCOL


def metadata(message: bytes) -> bytes:
    return message[8 : 8 + int.from_bytes(message[4:8], "little")]


def with_custom_metadata(rows: pa.Table) -> bytes:
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, rows.schema) as writer:
        writer.write_batch(rows.to_batches()[0], custom_metadata={"k": "v"})
    return arrow_messages(sink.getvalue().to_pybytes())[1]


# An empty Message table: a root offset, a vtable of no fields, and the table.
NO_HEADER = (8).to_bytes(4, "little") + b"\x04\x00\x04\x00" + (4).to_bytes(4, "little")


@pytest.mark.parametrize(
    ("message", "plain"),
    [
        pytest.param(metadata(BATCH), True, id="honest"),
        pytest.param(
            metadata(arrow_messages(arrow_stream(HONEST.rows, "lz4"))[1]), False, id="lz4"
        ),
        pytest.param(metadata(with_custom_metadata(HONEST.rows)), False, id="custom metadata"),
        pytest.param(metadata(SCHEMA_MESSAGE), False, id="schema"),
        pytest.param(metadata(DICTIONARY), False, id="dictionary"),
        pytest.param(NO_HEADER, False, id="no header"),
    ],
)
def test_only_a_plain_record_batch_reaches_pyarrow(message: bytes, plain: bool) -> None:
    """Read from the raw flatbuffer, before pyarrow parses the message."""
    assert protocol._plain_batch(message) is plain


@pytest.mark.parametrize("message", [b"", b"\x00", (2**20).to_bytes(4, "little")])
def test_metadata_too_short_to_read_is_refused(message: bytes) -> None:
    assert code_of(lambda: protocol._plain_batch(message)) is ReasonCode.DECODER_PROTOCOL


def test_an_honest_replayed_reply_is_accepted(tmp_path: Path) -> None:
    result = reply(tmp_path, HONEST_REPLY).decode(CHUNK, SIM_GL)
    assert result.rows.equals(HONEST.rows)


# ------------------------------------------------------------------------------ bounds


RECORDS = 100_000
SPAN = encode_spans(REFERENCE.decode(encode_frame([]), SIM_GL).spans)  # one six-byte record's
ONE_REJECT = reject(0, 0, 0)
THINGS = contract_of(contract_dict())
REJECTED = encode_frame([]) * RECORDS  # no record has the one column
ACCEPTED = b"".join(encode_frame([b"%06d" % n]) for n in range(RECORDS))


def measured(folder: Path, data: bytes, chunk: bytes) -> tuple[str, int]:
    """The parent's outcome for ``data`` as the reply to ``chunk``, and how much its process
    grew, framing included, in a process of its own.
    """
    files = {
        "contract.json": THINGS.model_dump_json().encode(),
        "chunk.bin": chunk,
        "reply.bin": data,
    }
    for name, content in files.items():
        (folder / name).write_bytes(content)
    done = subprocess.run(
        [sys.executable, str(MEASURE), *(str(folder / name) for name in files)],
        capture_output=True,
        check=True,
        timeout=60,
    )
    outcome, growth = done.stdout.split()
    return outcome.decode("ascii"), int(growth)


@functools.cache
def accepted() -> DecodeResult:
    return REFERENCE.decode(ACCEPTED, THINGS)


@functools.cache
def honest_spans() -> bytes:
    """The spans of 100,000 six-byte records, as the parent writes them."""
    return encode_spans(REFERENCE.decode(REJECTED, THINGS).spans)


def items(item: bytes, count: int) -> bytes:
    return b"[" + b",".join([item] * count) + b"]"


HONEST_SIZE = RECORDS * len(SPAN)  # 2 MB, the parent's own spans message


SPAN_CASES: dict[str, tuple[Callable[[], bytes] | None, bytes, str]] = {
    # Text where spans should be: the first key length runs past the message.
    "nulls": (lambda: items(b"null", 600_000), b"", "DECODER_PROTOCOL"),
    "numbers": (lambda: items(b"1", 1_500_000), b"", "DECODER_PROTOCOL"),
    "strings": (lambda: items(b'"a"', 600_000), b"", "DECODER_PROTOCOL"),
    "objects": (lambda: items(b"{}", 900_000), b"", "DECODER_PROTOCOL"),
    "nulls that fit": (lambda: items(b"null", 300_000), b"", "DECODER_PROTOCOL"),
    "objects that fit": (lambda: items(b"{}", 500_000), b"", "DECODER_PROTOCOL"),
    # Readable spans, the first of them empty.
    "zeros that fit": (lambda: bytes(HONEST_SIZE), b"", "SPANS_DO_NOT_TILE"),
    "zeros, longer": (lambda: bytes(5 * HONEST_SIZE), b"", "SPANS_DO_NOT_TILE"),
    # The parent's own spans. Without the cap of one reject per record, the second case
    # would build 1.5 million objects.
    "one reject too many": (None, ONE_REJECT * (RECORDS + 1), "DECODER_PROTOCOL"),
    "many rejects": (None, ONE_REJECT * 1_500_000, "DECODER_PROTOCOL"),
}


@pytest.mark.parametrize("case", SPAN_CASES)
def test_a_forged_reply_is_refused_without_building_from_it(
    growth: dict[str, tuple[str, int]], case: str
) -> None:
    """Parsing 600,000 of these items once took over 270 MB. Whatever the reply holds, the
    parent grows by no more than twice what the honest reply costs it.
    """
    outcome, grew = growth[case]
    assert outcome == SPAN_CASES[case][2]
    assert grew <= 2 * growth["honest rejects"][1], (grew, growth["honest rejects"])


def test_spans_that_are_not_the_parents_are_not_parsed() -> None:
    """A million spans of the right shape: the second does not start where the first ends,
    and the walk stops there.
    """
    data = messages(SPAN * 1_000_000, b"", BODY)
    assert code_of(lambda: read_back(data, CHUNK)) is ReasonCode.SPANS_DO_NOT_TILE


def test_a_gap_is_named_whatever_the_keys_cost() -> None:
    """Longer keys make the spans message longer than the parent's; it still does not tile."""
    gap = dataclasses.replace(SECOND, length=SECOND.length - 1, native_key=bytes(100))
    data = encode_reply(lie(spans=(FIRST, gap, THIRD)), NAMES)
    assert len(parts(data)[0]) > len(SPANS)
    assert code_of(lambda: read_back(data, CHUNK)) is ReasonCode.SPANS_DO_NOT_TILE


# ------------------------------------------------------------------------------ hostile Arrow


@functools.cache
def accepted_bound() -> int:
    expected = client.expect_reply(ACCEPTED, THINGS)
    return client._reply_bound(len(ACCEPTED), expected, THINGS)


def rows_reply(rows: bytes) -> bytes:
    """``rows`` as the Arrow stream of a reply that is otherwise honest to ``ACCEPTED``."""
    return messages(encode_spans(accepted().spans), b"", rows)


@functools.cache
def honest_batch() -> bytes:
    return arrow_messages(parts(encode_reply(accepted(), ["id"]))[2])[1]


def u32(data: bytes, at: int) -> int:
    return int.from_bytes(data[at : at + 4], "little")


def slot(meta: bytes, table: int, index: int) -> int:
    """Where a flatbuffer field is. Written apart from the parent's reader, on purpose."""
    vtable = table - int.from_bytes(meta[table : table + 4], "little", signed=True)
    return table + int.from_bytes(meta[vtable + 4 + 2 * index : vtable + 6 + 2 * index], "little")


def claiming(message: bytes, rows: int) -> bytes:
    """A batch message whose batch and every field node claim ``rows`` rows."""
    out = bytearray(message)
    meta = metadata(message)
    header = slot(meta, u32(meta, 0), 2)
    batch = header + u32(meta, header)
    struct.pack_into("<q", out, 8 + slot(meta, batch, 0), rows)
    nodes = slot(meta, batch, 1)
    vector = nodes + u32(meta, nodes)
    for node in range(u32(meta, vector)):
        struct.pack_into("<q", out, 8 + vector + 4 + 16 * node, rows)
    return bytes(out)


def offset_past(message: bytes, last: int, width: int) -> bytes:
    """``message`` with the one offset ``last`` in its body moved far past the data."""
    body = 8 + len(metadata(message))
    found = message[body:]
    honest = last.to_bytes(width, "little")
    assert found.count(honest) == 1
    at = body + found.index(honest)
    far = (1 << (8 * width - 2)).to_bytes(width, "little")
    return message[:at] + far + message[at + width :]


def null_columns() -> bytes:
    """P3: a schema of 230,000 null columns and no batch."""
    schema = pa.schema([(f"c{n}", pa.null()) for n in range(230_000)])
    return bytes(schema.serialize().to_pybytes()) + END


def many_columns(after_own_schema: bool) -> bytes:
    batch = pa.record_batch([pa.array([0])] * 20_000, names=[f"c{n}" for n in range(20_000)])
    schema = arrow_schema(THINGS) if after_own_schema else batch.schema
    return bytes(schema.serialize().to_pybytes() + batch.serialize().to_pybytes()) + END


def own_schema(batch: bytes) -> bytes:
    return bytes(arrow_schema(THINGS).serialize().to_pybytes()) + batch + END


def large(name: str, kind: pa.DataType, last: int) -> bytes:
    """``name`` as a 64-bit-offset column whose last offset points past its data."""
    rows = accepted().rows
    index = rows.schema.get_field_index(name)
    rows = rows.cast(rows.schema.set(index, pa.field(name, kind)))
    batch = offset_past(rows.to_batches()[0].serialize().to_pybytes(), last, 8)
    return bytes(rows.schema.serialize().to_pybytes()) + batch + END


def custom_metadata() -> bytes:
    sink = pa.BufferOutputStream()
    rows = accepted().rows
    with pa.ipc.new_stream(sink, rows.schema) as writer:
        tags = {f"k{n}": "v" * 100 for n in range(10_000)}
        writer.write_batch(rows.to_batches()[0], custom_metadata=tags)
    return bytes(sink.getvalue().to_pybytes())


ARROW_CASES: dict[str, Callable[[], bytes]] = {
    "P3 null columns": null_columns,
    "many columns": lambda: many_columns(False),
    "many in the batch": lambda: many_columns(True),
    "huge length": lambda: own_schema(claiming(honest_batch(), 2**62)),
    "large_string past its data": lambda: large("id", pa.large_string(), 6 * RECORDS),
    "large_binary past its data": lambda: large("_lp_native_key", pa.large_binary(), 11 * RECORDS),
    # In the parent's own schema, so only full validation finds it.
    "string past its data": lambda: own_schema(offset_past(honest_batch(), 6 * RECORDS, 4)),
    "custom metadata": custom_metadata,
}


@pytest.mark.parametrize("case", ARROW_CASES)
def test_a_forged_arrow_stream_costs_no_more_than_an_honest_one(
    growth: dict[str, tuple[str, int]], case: str
) -> None:
    """Each fits the reply bound, so it reaches the Arrow checks. P3 once grew the parent by
    136.5 MB for 12 MB; the honest reply costs it about 40 MB, framing included.
    """
    outcome, grew = growth[case]
    assert outcome == "DECODER_PROTOCOL"
    assert grew <= 2 * growth["honest rows"][1], (grew, growth["honest rows"])


@pytest.fixture(scope="module")
def growth(tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[str, int]]:
    """Every reply above and the two honest ones, each handled in a process of its own.

    They run a few at a time: a process's peak is its own, so they cannot disturb one another.
    """
    replies = {
        "honest rejects": (encode_reply(REFERENCE.decode(REJECTED, THINGS), ["id"]), REJECTED),
        "honest rows": (encode_reply(accepted(), ["id"]), ACCEPTED),
    }
    for name, (spans, rejects, _) in SPAN_CASES.items():
        sent = honest_spans() if spans is None else spans()
        replies[name] = (messages(sent, rejects, b""), REJECTED)
    for name, rows in ARROW_CASES.items():
        replies[name] = (rows_reply(rows()), ACCEPTED)
        assert len(replies[name][0]) <= accepted_bound(), name
    with ThreadPoolExecutor(max_workers=4) as pool:
        runs = {
            name: pool.submit(measured, tmp_path_factory.mktemp("reply"), data, chunk)
            for name, (data, chunk) in replies.items()
        }
        found = {name: run.result() for name, run in runs.items()}
    assert found["honest rejects"][0] == found["honest rows"][0] == "ACCEPTED"
    return found


def test_fields_named_like_protocol_words_are_honest(tmp_path: Path) -> None:
    contract = contract_of(
        contract_dict(
            fields=[
                ID,
                {"name": "index", "type": "integer", "nullable": False},
                {"name": "offset", "type": "integer", "nullable": False},
            ]
        )
    )
    chunk = encode_frame([b"1", b"x", b"2"]) * 3 + encode_frame([b"2", b"1", b"x"]) * 3
    got = ProcessRecordCore(timeout_s=30).decode(chunk, contract)
    assert [r.field for r in got.rejects] == ["index"] * 3 + ["offset"] * 3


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
    got = reply(tmp_path, encode_reply(expected, [f.name for f in contract.fields])).decode(
        chunk, contract
    )
    assert got.rows.equals(expected.rows)
    assert got.rejects == expected.rejects


# ------------------------------------------------------------------------------ reprs


def test_reprs_hold_no_values() -> None:
    sentinel = "SENTINELVALUE"
    chunk = record(entry_id=sentinel.encode(), description=sentinel.encode(), amount=b"987654321")
    result = decode(chunk, record(amount=b"x"))
    [frame, _] = iter_frames(chunk + record())
    expected = client.expect_reply(chunk, SIM_GL)
    shown = [repr(frame), repr(result.spans[0]), repr(result), str(result), repr(expected)]
    for text in shown:
        assert sentinel not in text
        assert "987654321" not in text
    assert shown[0] == f"Frame(offset=0, length={len(chunk)}, columns=11)"
    key_bytes = len(result.spans[0].native_key)
    assert shown[1] == f"RecordSpan(offset=0, length={len(chunk)}, key_bytes={key_bytes})"
    assert shown[2] == "DecodeResult(rows=1, spans=2, rejects=['AMOUNT_UNREPRESENTABLE'])"
    assert shown[4] == "Expected(spans=1, fields=11)"
