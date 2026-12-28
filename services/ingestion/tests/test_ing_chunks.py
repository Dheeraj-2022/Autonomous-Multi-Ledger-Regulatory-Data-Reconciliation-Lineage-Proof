"""The pure parts of capture: settings, keys, the parent's checks and the typed form. No stack."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Callable
from pathlib import Path

import duckdb
import pyarrow as pa
import pytest
from pydantic import ValidationError

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.ingestion.capture.chunks import (
    CaptureSettings,
    check_chunk,
    check_missing,
    check_rejects,
    chunk_key,
    commitments,
    event_key,
    frame_records,
    from_parquet,
    load_settings,
    to_parquet,
    typed_table,
)
from ledgerproof.ingestion.connector.base import RawChunk
from ledgerproof.ingestion.contract.model import load_contract
from ledgerproof.ingestion.decode.frames import MISSING, Frame, Missing, RecordSpan, encode_frame
from ledgerproof.ingestion.decode.protocol import DecodeResult, Reject
from ledgerproof.ingestion.decode.reference import ReferenceRecordCore
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.proof.merkle import leaf_hash, merkle_root, tree_head

ROOT = Path(__file__).resolve().parents[3]
CONTRACT = load_contract(
    ROOT / "config" / "sources" / "sim_gl.v1.yaml",
    ROOT / "config" / "schemas" / "source-contract.v1.schema.json",
)
SETTINGS_FILE = ROOT / "config" / "ingestion" / "capture.v1.yaml"
SETTINGS_SCHEMA = ROOT / "config" / "schemas" / "capture-settings.v1.schema.json"
SCHEMA = CONTRACT.fingerprint
K_BATCH = bytes(range(32))


def line(
    entry: str, number: int = 1, amount: bytes = b"1.10", **change: bytes | Missing | None
) -> bytes:
    columns: dict[str, bytes | Missing | None] = {
        "entry_id": entry.encode(),
        "line_no": str(number).encode(),
        "legal_entity": b"SIM-LE-1",
        "ledger": b"GL",
        "period": b"2026-11",
        "account": b"SIM-ACC-1",
        "currency": b"INR",
        "side": b"D",
        "amount": amount,
        "posting_date": b"2026-11-30",
        "description": None,
    }
    columns.update(change)
    return encode_frame([columns[f.name] for f in CONTRACT.fields])


def raw_chunk(*records: bytes) -> RawChunk:
    keys = [span.native_key for span, _ in frame_records(b"".join(records), CONTRACT)]
    return RawChunk(data=b"".join(records), native_keys=tuple(keys))


def refused(call: Callable[..., object], *args: object) -> ReasonCode:
    with pytest.raises(IngestError) as caught:
        call(*args)
    return caught.value.code


# ---------------------------------------------------------------- settings


def test_committed_settings_load_and_hold_the_brief_caps() -> None:
    settings = load_settings(SETTINGS_FILE, SETTINGS_SCHEMA)
    assert settings == CaptureSettings(version=1)
    assert settings.max_records_per_chunk == 10_000
    assert settings.max_chunk_bytes == 16 * 1024 * 1024
    assert settings.decode_attempts == 3


@pytest.mark.parametrize(
    "change",
    [
        {"max_records_per_chunk": 50_001},
        {"max_records_per_chunk": 0},
        {"max_chunk_bytes": 64 * 1024 * 1024 + 1},
        {"decode_attempts": 0},
        {"surprise": 1},
        {"version": 2},
    ],
)
def test_settings_outside_the_schema_are_refused(change: dict[str, object], tmp_path: Path) -> None:
    path = tmp_path / "capture.yaml"
    path.write_text(json.dumps({"version": 1, **change}), encoding="utf-8")
    assert refused(load_settings, path, SETTINGS_SCHEMA) is ReasonCode.SETTINGS_INVALID


def test_unreadable_settings_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "capture.yaml"
    path.write_text("version: [1", encoding="utf-8")
    assert refused(load_settings, path, SETTINGS_SCHEMA) is ReasonCode.SETTINGS_INVALID
    assert refused(load_settings, tmp_path / "absent.yaml", SETTINGS_SCHEMA) is (
        ReasonCode.SETTINGS_INVALID
    )


def test_the_model_holds_the_same_limits_as_the_schema() -> None:
    with pytest.raises(ValidationError):
        CaptureSettings(version=1, max_records_per_chunk=50_001)


# ---------------------------------------------------------------- keys


def test_chunk_key_names_batch_and_position() -> None:
    a, b = bytes(32), bytes([1]) * 32
    assert (
        chunk_key(a, 0)
        == hashlib.sha256(
            canonical_bytes({"t": "lp/l01/chunk/1", "batch": a.hex(), "seq": 0})
        ).digest()
    )
    assert len({chunk_key(a, 0), chunk_key(a, 1), chunk_key(b, 0)}) == 3


def test_event_key_is_retry_stable_and_names_the_step() -> None:
    first = event_key("run-1", "land", "journal_lines", 3)
    assert first == event_key("run-1", "land", "journal_lines", 3)
    others = {
        event_key("run-2", "land", "journal_lines", 3),
        event_key("run-1", "decode", "journal_lines", 3),
        event_key("run-1", "land", "other", 3),
        event_key("run-1", "land", "journal_lines", 4),
        event_key("run-1", "pin"),
    }
    assert first not in others
    assert len(others) == 5


# ---------------------------------------------------------------- the chunk a source sends


def test_an_honest_chunk_gives_the_parents_own_spans() -> None:
    chunk = raw_chunk(line("E1"), line("E2"))
    spans = check_chunk(chunk, CONTRACT, CaptureSettings(version=1))
    assert [s.native_key for s in spans] == list(chunk.native_keys)
    assert sum(s.length for s in spans) == len(chunk.data)
    assert (
        check_chunk(RawChunk(data=b"", native_keys=()), CONTRACT, CaptureSettings(version=1)) == ()
    )


def test_a_chunk_over_either_cap_is_refused() -> None:
    chunk = raw_chunk(line("E1"), line("E2"))
    few = CaptureSettings(version=1, max_records_per_chunk=1)
    small = CaptureSettings(version=1, max_chunk_bytes=len(chunk.data) - 1)
    assert refused(check_chunk, chunk, CONTRACT, few) is ReasonCode.SOURCE_CHUNK_OVERSIZE
    assert refused(check_chunk, chunk, CONTRACT, small) is ReasonCode.SOURCE_CHUNK_OVERSIZE


@pytest.mark.parametrize(
    "chunk",
    [
        RawChunk(data=line("E1"), native_keys=()),  # a record nobody named
        RawChunk(data=line("E1") + b"\x00", native_keys=raw_chunk(line("E1")).native_keys),
        RawChunk(data=encode_frame([b"E1"]), native_keys=(b"\x01",)),  # wrong column count
        RawChunk(data=line("E1"), native_keys=raw_chunk(line("E2")).native_keys),
    ],
    ids=["unnamed", "trailing-bytes", "column-count", "other-key"],
)
def test_a_chunk_that_disagrees_with_its_own_keys_is_refused(chunk: RawChunk) -> None:
    code = refused(check_chunk, chunk, CONTRACT, CaptureSettings(version=1))
    assert code is ReasonCode.SOURCE_HOST_PROTOCOL


# ---------------------------------------------------------------- what the decoder claims

GOOD = line("E1")
NOT_UTF8 = line("E2", description=b"\xff")
SHORT = encode_frame([b"E3"])
CHUNK = GOOD + NOT_UTF8 + SHORT + b"\x00\x00"  # the last two bytes cannot be framed


def decoded() -> tuple[list[tuple[RecordSpan, Frame | None]], DecodeResult]:
    found = frame_records(CHUNK, CONTRACT)
    return found, ReferenceRecordCore().decode(CHUNK, CONTRACT)


def test_honest_rejects_pass() -> None:
    found, result = decoded()
    assert [r.code for r in result.rejects] == [
        ReasonCode.TEXT_NOT_UTF8,
        ReasonCode.COLUMN_COUNT_MISMATCH,
        ReasonCode.FRAME_MALFORMED,
    ]
    check_rejects(found, result, CONTRACT)


@pytest.mark.parametrize(
    "rejects",
    [
        (
            Reject(1, ReasonCode.FRAME_MALFORMED, None),
            Reject(2, ReasonCode.COLUMN_COUNT_MISMATCH, None),
            Reject(3, ReasonCode.FRAME_MALFORMED, None),
        ),
        (
            Reject(1, ReasonCode.TEXT_NOT_UTF8, "no_such_field"),
            Reject(2, ReasonCode.COLUMN_COUNT_MISMATCH, None),
            Reject(3, ReasonCode.FRAME_MALFORMED, None),
        ),
        (
            Reject(1, ReasonCode.TEXT_NOT_UTF8, None),
            Reject(2, ReasonCode.COLUMN_COUNT_MISMATCH, None),
            Reject(3, ReasonCode.FRAME_MALFORMED, None),
        ),
        (
            Reject(1, ReasonCode.TEXT_NOT_UTF8, "description"),
            Reject(2, ReasonCode.NULL_NOT_ALLOWED, "entry_id"),
            Reject(3, ReasonCode.FRAME_MALFORMED, None),
        ),
        (
            Reject(1, ReasonCode.TEXT_NOT_UTF8, "description"),
            Reject(2, ReasonCode.COLUMN_COUNT_MISMATCH, None),
            Reject(3, ReasonCode.VALUE_UNPARSEABLE, "amount"),
        ),
        (
            Reject(1, ReasonCode.TEXT_NOT_UTF8, "description"),
            Reject(2, ReasonCode.COLUMN_COUNT_MISMATCH, "entry_id"),
            Reject(3, ReasonCode.FRAME_MALFORMED, None),
        ),
    ],
    ids=[
        "framed-called-malformed",
        "unknown-field",
        "field-level-without-field",
        "short-called-null",
        "remainder-called-value",
        "frame-level-with-field",
    ],
)
def test_a_reject_that_does_not_fit_the_parents_framing_is_refused(
    rejects: tuple[Reject, ...],
) -> None:
    found, result = decoded()
    forged = dataclasses.replace(result, rejects=rejects)
    code = refused(check_rejects, found, forged, CONTRACT)
    assert code is ReasonCode.DECODER_PROTOCOL


def test_an_unframable_record_must_be_rejected() -> None:
    # The counts add up, but the reject sits on the good record and the short one has none.
    chunk = GOOD + SHORT
    found = frame_records(chunk, CONTRACT)
    result = ReferenceRecordCore().decode(chunk, CONTRACT)
    forged = dataclasses.replace(
        result, rejects=(Reject(0, ReasonCode.VALUE_UNPARSEABLE, "amount"),)
    )
    assert refused(check_rejects, found, forged, CONTRACT) is ReasonCode.DECODER_PROTOCOL


def test_one_record_is_rejected_at_most_once() -> None:
    found, result = decoded()
    first = result.rejects[0]
    forged = dataclasses.replace(result, rejects=(first, first, result.rejects[2]))
    assert refused(check_rejects, found, forged, CONTRACT) is ReasonCode.DECODER_PROTOCOL


def test_rows_and_rejects_must_account_for_every_record() -> None:
    found, result = decoded()
    assert refused(check_rejects, found[:-1], result, CONTRACT) is ReasonCode.DECODER_PROTOCOL


def test_missing_is_checked_against_the_contract() -> None:
    chunk = line("E1", description=MISSING)
    rows = ReferenceRecordCore().decode(chunk, CONTRACT).rows
    assert rows.column("_lp_missing").to_pylist() == [["description"]]
    check_missing(rows, CONTRACT)
    for forged in (["entry_id"], ["no_such_field"]):
        bad = rows.set_column(
            rows.schema.get_field_index("_lp_missing"),
            "_lp_missing",
            pa.array([forged], pa.list_(pa.string())),
        )
        assert refused(check_missing, bad, CONTRACT) is ReasonCode.DECODER_PROTOCOL
    # Claimed missing, but a value is there.
    present = ReferenceRecordCore().decode(line("E1", description=b"x"), CONTRACT).rows
    claimed = present.set_column(
        present.schema.get_field_index("_lp_missing"),
        "_lp_missing",
        pa.array([["description"]], pa.list_(pa.string())),
    )
    assert refused(check_missing, claimed, CONTRACT) is ReasonCode.DECODER_PROTOCOL


# ---------------------------------------------------------------- commitments and the typed form


def test_commitments_come_from_the_leaf_entries() -> None:
    chunk = GOOD + line("E9")
    spans = [span for span, _ in frame_records(chunk, CONTRACT)]
    entries = ReferenceRecordCore().commit(chunk, spans, K_BATCH, 5, SCHEMA)
    found = commitments(entries)
    assert [len(c) for c in found] == [32, 32]
    assert found[0].hex() == json.loads(entries[0])["commitment"]


def test_tree_head_of_leaf_hashes_is_the_root_of_the_entries() -> None:
    entries = [bytes([n]) * 3 for n in range(7)]
    assert tree_head([leaf_hash(e) for e in entries]) == merkle_root(entries)
    assert tree_head([]) == hashlib.sha256(b"").digest()


def test_typed_table_carries_the_record_envelope_and_round_trips() -> None:
    chunk = GOOD + NOT_UTF8 + line("E9", amount=b"12345678901234567890123456789012345678")
    found = frame_records(chunk, CONTRACT)
    spans = [span for span, _ in found]
    result = ReferenceRecordCore().decode(chunk, CONTRACT)
    entries = ReferenceRecordCore().commit(chunk, spans, K_BATCH, 100, SCHEMA)
    table = typed_table(result.rows, spans, 100, 7, commitments(entries))
    envelope = [
        "_lp_pos",
        "_lp_native_key",
        "_lp_chunk",
        "_lp_offset",
        "_lp_length",
        "_lp_commitment",
    ]
    assert set(envelope) <= set(table.schema.names)
    assert table.column("_lp_pos").to_pylist() == [100, 102]  # the rejected record keeps 101
    assert table.column("_lp_chunk").to_pylist() == [7, 7]
    assert table.column("_lp_commitment").to_pylist() == [
        commitments(entries)[0],
        commitments(entries)[2],
    ]
    back = from_parquet(to_parquet(table))
    assert back.equals(table)
    connection = duckdb.connect()
    connection.register("typed", back)
    row = connection.execute(
        "SELECT typeof(amount), CAST(amount AS VARCHAR) FROM typed WHERE _lp_pos = 102"
    ).fetchone()
    assert row is not None
    kind, value = row
    assert (kind, value) == ("DECIMAL(38,0)", "12345678901234567890123456789012345678")


def test_typed_table_refuses_a_row_at_no_span() -> None:
    result = ReferenceRecordCore().decode(GOOD, CONTRACT)
    spans = [span for span, _ in frame_records(GOOD, CONTRACT)]
    moved = [dataclasses.replace(spans[0], offset=1)]
    code = refused(typed_table, result.rows, moved, 0, 0, [bytes(32)])
    assert code is ReasonCode.DECODER_PROTOCOL


def test_unreadable_parquet_is_refused() -> None:
    assert refused(from_parquet, b"not parquet") is ReasonCode.CAPTURE_INCONSISTENT
