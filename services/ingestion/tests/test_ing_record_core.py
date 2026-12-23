"""The source contract, the reference decoder and the parent's distrust of the decoder child."""

from __future__ import annotations

import dataclasses
import io
import json
import sys
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from ledgerproof.ingestion.contract.model import ContractError, SourceContract, load_contract
from ledgerproof.ingestion.decode import worker
from ledgerproof.ingestion.decode.client import ProcessRecordCore
from ledgerproof.ingestion.decode.frames import MAX_CHUNK_BYTES, MISSING, Missing, encode_frame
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
    back = decode_reply(encode_reply(result))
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
    assert decode_reply(out.getvalue()).rows.equals(REFERENCE.decode(chunk, SIM_GL).rows)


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
    argv = [sys.executable, "-I", str(FAKE), mode, *([str(path)] if path else [])]
    return ProcessRecordCore(argv=argv, **limits)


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


def test_the_real_worker_is_held_to_its_memory_limit() -> None:
    """The chunk alone does not fit under the limit, and does fit under the default one.

    A failed allocation in Python is ``MemoryError`` (``DECODER_OVERSIZE``). One in native code
    can abort the process instead, which the parent can only call a crash: on Linux the Rust
    parser of the request header does that.
    """
    chunk = bytes(MAX_CHUNK_BYTES)
    assert len(ProcessRecordCore(timeout_s=30).decode(chunk, SIM_GL).rejects) == 1
    core = ProcessRecordCore(max_rss_bytes=MAX_CHUNK_BYTES, timeout_s=30)
    refusals = {ReasonCode.DECODER_OVERSIZE, ReasonCode.DECODER_CRASHED}
    assert code_of(lambda: core.decode(chunk, SIM_GL)) in refusals


def test_the_real_worker_exits_if_it_cannot_limit_itself() -> None:
    core = ProcessRecordCore(max_rss_bytes=0, timeout_s=30)
    assert code_of(lambda: core.decode(record(), SIM_GL)) is ReasonCode.DECODER_CRASHED


def test_worker_environment_has_no_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LP_TEST_SENTINEL", "synthetic")
    seen = tmp_path / "environment.json"
    core = fake_core("environment", seen)
    assert code_of(lambda: core.decode(record(), SIM_GL)) is ReasonCode.DECODER_CRASHED
    # The parent passes nothing. CPython on Linux sets LC_CTYPE itself in a C locale.
    assert set(json.loads(seen.read_text(encoding="utf-8"))) <= {"LC_CTYPE"}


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
        pytest.param(lie(rejects=(ON_THE_THIRD, ON_THE_THIRD)), id="rejected twice"),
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
        pytest.param(messages(b"[" * 100_000, BODY), id="deeply nested"),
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
