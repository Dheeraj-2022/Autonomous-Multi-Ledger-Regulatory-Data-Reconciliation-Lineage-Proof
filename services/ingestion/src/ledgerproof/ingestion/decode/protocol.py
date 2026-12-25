"""The record core's interface, and the messages between the parent and the decoder child.

A message is a ``u32be`` length and that many bytes. A request is two: a canonical-JSON header
and the chunk. A reply is three, in this order:

1. the spans, each ``u64 offset, u64 length, u32 key length`` and the native key;
2. the rejects, each ``u32 span index, u8 code, u16 field``, all big-endian and fixed in width,
   where code indexes ``REJECT_CODES`` and field is 1 more than the contract's, or 0 for none;
3. the rows, as an Arrow IPC stream.

Each side reads the other's messages as untrusted input. Nothing in a reply is parsed as text:
the parent compares the spans with its own and reads the rejects at their fixed width.
"""

from __future__ import annotations

import io
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from typing import BinaryIO, Final, Literal, Protocol

import pyarrow as pa
from pydantic import BaseModel, ConfigDict

from ledgerproof.core.canonical import CanonicalValue, canonical_bytes
from ledgerproof.ingestion.contract.model import SourceContract
from ledgerproof.ingestion.decode.frames import MAX_CHUNK_BYTES, RecordSpan
from ledgerproof.ingestion.errors import IngestError, ReasonCode

PROTOCOL: Final = "lp/l01/decode/1"
MAX_REQUEST_HEADER_BYTES: Final = 1024 * 1024
_LENGTH: Final = 4
_SPAN: Final = struct.Struct(">QQI")  # offset, length, key length
_REJECT: Final = struct.Struct(">IBH")  # span index, code, field
REJECT_BYTES: Final = _REJECT.size
# The reasons a decoder may give for refusing a record. A reply can name no other.
REJECT_CODES: Final = (
    ReasonCode.FRAME_MALFORMED,
    ReasonCode.COLUMN_COUNT_MISMATCH,
    ReasonCode.NULL_NOT_ALLOWED,
    ReasonCode.FIELD_MISSING,
    ReasonCode.TEXT_NOT_UTF8,
    ReasonCode.VALUE_UNPARSEABLE,
    ReasonCode.AMOUNT_UNREPRESENTABLE,
    ReasonCode.CURRENCY_MALFORMED,
)


@dataclass(frozen=True, slots=True)
class Reject:
    """One refused record: its span's index in the chunk and the field's name, never a value."""

    index: int
    code: ReasonCode
    field: str | None


@dataclass(frozen=True, slots=True, repr=False)
class DecodeResult:
    rows: pa.Table
    spans: tuple[RecordSpan, ...]
    rejects: tuple[Reject, ...]

    def __repr__(self) -> str:
        """Counts and reason codes only: an Arrow table prints its values."""
        codes = [reject.code.value for reject in self.rejects]
        return f"DecodeResult(rows={self.rows.num_rows}, spans={len(self.spans)}, rejects={codes})"


class RecordCore(Protocol):
    def decode(self, chunk: bytes, contract: SourceContract) -> DecodeResult: ...

    def commit(
        self, chunk: bytes, spans: Sequence[RecordSpan], k_batch: bytes, start: int, schema: str
    ) -> list[bytes]:
        """The leaf entry of every span, rejected ones included; positions start at ``start``."""
        ...


class _Header(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class _Request(_Header):
    protocol: Literal["lp/l01/decode/1"]
    contract: dict[str, object]


def _unreadable() -> IngestError:
    return IngestError(ReasonCode.DECODER_PROTOCOL)


def write_message(stream: BinaryIO, payload: bytes) -> None:
    stream.write(len(payload).to_bytes(_LENGTH, "big"))
    stream.write(payload)


def _read_exactly(stream: BinaryIO, size: int) -> bytes:
    data = stream.read(size)
    if len(data) != size:
        raise _unreadable()
    return data


def read_message(stream: BinaryIO, max_bytes: int) -> bytes:
    size = int.from_bytes(_read_exactly(stream, _LENGTH), "big")
    if size > max_bytes:
        raise _unreadable()
    return _read_exactly(stream, size)


def encode_request(chunk: bytes, contract: SourceContract) -> bytes:
    out = io.BytesIO()
    header: dict[str, CanonicalValue] = {
        "protocol": PROTOCOL,
        "contract": contract.model_dump(mode="json"),
    }
    write_message(out, canonical_bytes(header))
    write_message(out, chunk)
    return out.getvalue()


def read_request(stream: BinaryIO) -> tuple[SourceContract, bytes]:
    """In the child. Raises ``IngestError`` or ``ValueError``."""
    header = _Request.model_validate_json(read_message(stream, MAX_REQUEST_HEADER_BYTES))
    contract = SourceContract.model_validate_json(canonical_bytes(header.model_dump()["contract"]))
    return contract, read_message(stream, MAX_CHUNK_BYTES)


def encode_spans(spans: Sequence[RecordSpan]) -> bytes:
    """The one way to write a list of spans, in the child and in the parent."""
    return b"".join(_SPAN.pack(s.offset, s.length, len(s.native_key)) + s.native_key for s in spans)


def encode_reply(result: DecodeResult, fields: Sequence[str]) -> bytes:
    """``fields`` are the contract's field names, in order."""
    rejects = b"".join(
        _REJECT.pack(
            r.index,
            REJECT_CODES.index(r.code),
            0 if r.field is None else fields.index(r.field) + 1,
        )
        for r in result.rejects
    )
    rows = pa.BufferOutputStream()
    with pa.ipc.new_stream(rows, result.rows.schema) as writer:
        writer.write_table(result.rows)
    out = io.BytesIO()
    write_message(out, encode_spans(result.spans))
    write_message(out, rejects)
    write_message(out, rows.getvalue().to_pybytes())
    return out.getvalue()


def _is_compressed(metadata: bytes) -> bool:
    """Whether a record batch's flatbuffer ``Message`` declares compressed buffers."""

    def number(at: int, size: int) -> int:
        return int.from_bytes(metadata[at : at + size], "little", signed=size == _LENGTH)

    def field(table: int, index: int) -> int:
        """Where a table's field is, or 0 if it is absent."""
        vtable = table - number(table, _LENGTH)
        slot = 4 + 2 * index
        offset = number(vtable + slot, 2) if slot < number(vtable, 2) else 0
        return table + offset if offset else 0

    header = field(number(0, _LENGTH), 2)  # Message.header
    return field(header + number(header, _LENGTH), 3) != 0  # RecordBatch.compression


def _read_rows(data: bytes) -> pa.Table:
    """Read the Arrow stream, which holds at most one uncompressed record batch.

    Compression would undo the reply's size bound, and so would a great many tiny batches:
    each costs far more memory than its bytes.
    """
    batches = 0
    for message in pa.ipc.MessageReader.open_stream(pa.py_buffer(data)):
        if message.type == "schema":
            continue
        batches += 1
        compressed = message.type != "record batch" or _is_compressed(message.metadata.to_pybytes())
        if compressed or batches > 1:
            raise _unreadable()
    return pa.ipc.open_stream(pa.py_buffer(data)).read_all()


def _take_message(data: memoryview, at: int, max_bytes: int) -> tuple[memoryview, int]:
    """The message at ``at``, not copied, and where the next one starts."""
    start = at + _LENGTH
    size = int.from_bytes(data[at:start], "big")
    if start > len(data) or size > max_bytes or size > len(data) - start:
        raise _unreadable()
    return data[start : start + size], start + size


def _span_refusal(claimed: memoryview, chunk_length: int) -> ReasonCode:
    """Why spans that are not the parent's own are refused: by name only.

    The reply is refused either way. This walks the numbers, keeping nothing, to tell spans
    that do not cover the chunk from spans that cover it differently.
    """
    at = end = 0
    while len(claimed) - at >= _SPAN.size:
        offset, length, key_length = _SPAN.unpack_from(claimed, at)
        if offset != end or length < 1:
            return ReasonCode.SPANS_DO_NOT_TILE
        end += length
        at += _SPAN.size + key_length
    if at != len(claimed) or end != chunk_length:
        return ReasonCode.SPANS_DO_NOT_TILE
    return ReasonCode.DECODER_PROTOCOL


def _rejects(data: memoryview, fields: Sequence[str]) -> tuple[Reject, ...]:
    found = []
    for index, code, field in _REJECT.iter_unpack(data):
        if code >= len(REJECT_CODES) or field > len(fields):
            raise _unreadable()
        found.append(Reject(index, REJECT_CODES[code], fields[field - 1] if field else None))
    return tuple(found)


def decode_reply(
    data: bytes | bytearray, *, spans: tuple[RecordSpan, ...], fields: Sequence[str]
) -> DecodeResult:
    """In the parent. ``spans`` are the parent's own framing of the chunk it sent.

    The reply's spans must be those, byte for byte; they are compared and never turned into
    objects, and the result carries the parent's. The rejects message may be no longer than
    one reject per span, so it cannot make more objects than the chunk has records. The row
    values and the rejects' indexes are still the child's claims: the caller checks them.
    """
    view = memoryview(data)
    expected = encode_spans(spans)
    claimed, at = _take_message(view, 0, len(expected))
    if claimed != expected:
        raise IngestError(_span_refusal(claimed, sum(span.length for span in spans)))
    rejected, at = _take_message(view, at, len(spans) * _REJECT.size)
    row_bytes, at = _take_message(view, at, len(data))
    if at != len(data) or len(rejected) % _REJECT.size:
        raise _unreadable()
    rejects = _rejects(rejected, fields)
    try:
        rows = _read_rows(bytes(row_bytes))
    except (ValueError, TypeError, KeyError, OSError, pa.ArrowException):
        raise _unreadable() from None
    return DecodeResult(rows, spans, rejects)
