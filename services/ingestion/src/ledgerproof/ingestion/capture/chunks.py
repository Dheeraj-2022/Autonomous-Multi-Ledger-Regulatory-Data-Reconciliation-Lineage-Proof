"""The pure parts of capture: limits, keys, the parent's checks, and the typed form (F3, F6).

Nothing here touches a store or a source. The checks hold a source's reply and a decoder's
reply to the parent's own framing of the same bytes; a reply that disagrees is refused whole.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import Final, Literal

import jsonschema
import pyarrow as pa
import pyarrow.parquet as pq
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.ingestion.connector.base import RawChunk
from ledgerproof.ingestion.contract.model import SourceContract
from ledgerproof.ingestion.decode.frames import MAX_CHUNK_BYTES, Frame, RecordSpan, split_records
from ledgerproof.ingestion.decode.protocol import DecodeResult
from ledgerproof.ingestion.errors import IngestError, ReasonCode

_FRAME_LEVEL: Final = frozenset({ReasonCode.FRAME_MALFORMED, ReasonCode.COLUMN_COUNT_MISMATCH})
ENVELOPE: Final = (
    "_lp_pos",
    "_lp_native_key",
    "_lp_chunk",
    "_lp_offset",
    "_lp_length",
    "_lp_commitment",
)

Found = Sequence[tuple[RecordSpan, Frame | None]]


class CaptureSettings(BaseModel):
    """``config/ingestion/capture.v1.yaml``; the same limits as its JSON Schema."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    version: Literal[1]
    max_records_per_chunk: int = Field(default=10_000, ge=1, le=50_000)
    max_chunk_bytes: int = Field(default=16 * 1024 * 1024, ge=1, le=MAX_CHUNK_BYTES)
    decode_attempts: int = Field(default=3, ge=1, le=5)
    decode_backoff_s: int = Field(default=2, ge=0, le=60)
    retention_days: int = Field(default=1, ge=1, le=36_500)


def load_settings(path: Path, schema_path: Path) -> CaptureSettings:
    """JSON Schema first, then the model. A failure names neither a value nor the file's text."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        schema = json.loads(schema_path.read_text(encoding="utf-8"), parse_float=Decimal)
        jsonschema.validate(data, schema, cls=jsonschema.Draft202012Validator)
        return CaptureSettings.model_validate_json(json.dumps(data))
    except (OSError, yaml.YAMLError, jsonschema.ValidationError, ValidationError):
        raise IngestError(ReasonCode.SETTINGS_INVALID) from None


def chunk_key(batch_key: bytes, seq: int) -> bytes:
    """The name of one chunk of one batch, in the metadata store."""
    body = canonical_bytes({"t": "lp/l01/chunk/1", "batch": batch_key.hex(), "seq": seq})
    return hashlib.sha256(body).digest()


def event_key(run_id: str, step: str, obj: str = "", pos: int = 0) -> bytes:
    """The audit event key of one step: no attempt, clock or chance, so a retry makes it again."""
    body = canonical_bytes(
        {"t": "lp/l01/event/1", "run": run_id, "step": step, "object": obj, "pos": pos}
    )
    return hashlib.sha256(body).digest()


def frame_records(data: bytes, contract: SourceContract) -> list[tuple[RecordSpan, Frame | None]]:
    """The parent's own framing of a chunk, every byte in some span."""
    return list(split_records(data, len(contract.fields), contract.key_positions))


def check_chunk(
    chunk: RawChunk, contract: SourceContract, settings: CaptureSettings
) -> tuple[RecordSpan, ...]:
    """A source's reply, held to the caps and to the parent's own framing of its bytes.

    Every byte must sit in a well-framed record, and the records' native keys must be the ones
    the source named, in its order. ``SOURCE_HOST_PROTOCOL`` otherwise.
    """
    if (
        len(chunk.native_keys) > settings.max_records_per_chunk
        or len(chunk.data) > settings.max_chunk_bytes
    ):
        raise IngestError(ReasonCode.SOURCE_CHUNK_OVERSIZE, object=contract.object)
    found = frame_records(chunk.data, contract)
    keys = [span.native_key for span, _ in found]
    if any(frame is None or not span.native_key for span, frame in found) or keys != list(
        chunk.native_keys
    ):
        raise IngestError(ReasonCode.SOURCE_HOST_PROTOCOL, object=contract.object)
    return tuple(span for span, _ in found)


def _refused() -> IngestError:
    return IngestError(ReasonCode.DECODER_PROTOCOL)


def check_rejects(found: Found, result: DecodeResult, contract: SourceContract) -> None:
    """Each reject must fit the record the parent framed at its index.

    A record the parent could not frame, or framed with the wrong number of columns, must be
    rejected for exactly that, with no field. Any other reject names a contract field and a
    field-level code. Rows and rejects together account for every record.
    """
    names = {field.name for field in contract.fields}
    if result.rows.num_rows + len(result.rejects) != len(found):
        raise _refused()
    rejected: set[int] = set()
    for reject in result.rejects:
        if not 0 <= reject.index < len(found) or reject.index in rejected:
            raise _refused()
        rejected.add(reject.index)
        _, frame = found[reject.index]
        if frame is None:
            fits = reject.code is ReasonCode.FRAME_MALFORMED and reject.field is None
        elif len(frame.columns) != len(contract.fields):
            fits = reject.code is ReasonCode.COLUMN_COUNT_MISMATCH and reject.field is None
        else:
            fits = reject.code not in _FRAME_LEVEL and reject.field in names
        if not fits:
            raise _refused()
    for index, (_, frame) in enumerate(found):
        unframable = frame is None or len(frame.columns) != len(contract.fields)
        if unframable and index not in rejected:
            raise _refused()


def check_missing(rows: pa.Table, contract: SourceContract) -> None:
    """A field said to be missing is a nullable contract field, and its value is null."""
    nullable = {field.name for field in contract.fields if field.nullable}
    for index, missing in enumerate(rows.column("_lp_missing").to_pylist()):
        for name in missing:
            if name not in nullable or rows.column(name)[index].is_valid:
                raise _refused()


def commitments(entries: Sequence[bytes]) -> list[bytes]:
    """Each record's content commitment, from its leaf entry (``lp/l01/leaf/1``)."""
    return [
        bytes.fromhex(json.loads(entry, parse_float=Decimal)["commitment"]) for entry in entries
    ]


def typed_table(
    rows: pa.Table,
    spans: Sequence[RecordSpan],
    first_pos: int,
    seq: int,
    record_commitments: Sequence[bytes],
) -> pa.Table:
    """The decoded rows with the record envelope of F6.

    ``spans`` are the chunk's spans, the first at position ``first_pos``; a rejected record
    keeps its position, so the positions of rows can have gaps.
    """
    at = {span.offset: index for index, span in enumerate(spans)}
    positions: list[int] = []
    committed: list[bytes] = []
    for offset in rows.column("_lp_offset").to_pylist():
        index = at.get(offset)
        if index is None:
            raise _refused()
        positions.append(first_pos + index)
        committed.append(record_commitments[index])
    count = rows.num_rows
    return (
        rows.append_column("_lp_pos", pa.array(positions, pa.int64()))
        .append_column("_lp_chunk", pa.array([seq] * count, pa.int64()))
        .append_column("_lp_commitment", pa.array(committed, pa.binary(32)))
    )


def to_parquet(table: pa.Table) -> bytes:
    sink = pa.BufferOutputStream()
    pq.write_table(table, sink, compression="zstd")
    return bytes(sink.getvalue().to_pybytes())


def from_parquet(data: bytes) -> pa.Table:
    try:
        return pq.read_table(pa.BufferReader(data))
    except (pa.ArrowException, OSError):
        raise IngestError(ReasonCode.CAPTURE_INCONSISTENT) from None
