"""The record core's interface, and the messages between the parent and the decoder child.

A message is a ``u32be`` length and that many bytes. A request is two: a canonical-JSON header
and the chunk. A reply is three, in this order:

1. the spans, each ``u64 offset, u64 length, u32 key length`` and the native key;
2. the rejects, each ``u32 span index, u8 code, u16 field``, all big-endian and fixed in width,
   where code indexes ``REJECT_CODES`` and field is 1 more than the contract's, or 0 for none;
3. the rows, as an Arrow IPC stream of exactly three messages: the schema, one uncompressed
   record batch without custom metadata, and the end-of-stream marker.

Each side reads the other's messages as untrusted input. Nothing in a reply is parsed as text.
The parent compares the spans and the Arrow schema message with its own, byte for byte, and
reads the rejects at their fixed width, so what it builds from a reply is bounded by the
chunk's record count and the contract's column count, not by what the child declares.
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
# Arrow IPC framing (format/Message.fbs): every message starts with the continuation marker
# and a little-endian u32 metadata length; a zero length ends the stream.
_CONTINUATION: Final = b"\xff\xff\xff\xff"
_END_OF_STREAM: Final = _CONTINUATION + bytes(4)
_PREFIX: Final = len(_CONTINUATION) + 4
# Field slots of the flatbuffer tables read before pyarrow sees a batch's metadata.
_MESSAGE_HEADER_TYPE: Final = 1  # a union takes two slots: its type, then its value
_MESSAGE_HEADER: Final = 2
_MESSAGE_CUSTOM_METADATA: Final = 4
_HEADER_RECORD_BATCH: Final = 3
_BATCH_COMPRESSION: Final = 3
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


@dataclass(frozen=True, slots=True, repr=False)
class Expected:
    """What an honest reply to one chunk holds, worked out once by the parent from its own
    framing of the chunk and the contract's schema. Build it with ``expect``.
    """

    spans: tuple[RecordSpan, ...]
    spans_message: bytes
    fields: tuple[str, ...]
    schema: pa.Schema
    schema_message: bytes
    max_batch_metadata: int

    def __repr__(self) -> str:
        """Counts only: the spans message holds native keys."""
        return f"Expected(spans={len(self.spans)}, fields={len(self.fields)})"


def expect(spans: Sequence[RecordSpan], fields: Sequence[str], schema: pa.Schema) -> Expected:
    """``fields`` are the contract's field names in order, ``schema`` the rows' schema.

    The longest batch metadata an honest reply can have is the parent's own for one row:
    every number in it has a fixed width, and only a batch of no rows leaves some out.
    """
    one_row = pa.RecordBatch.from_arrays([pa.nulls(1, f.type) for f in schema], schema=schema)
    batch = one_row.serialize().to_pybytes()
    return Expected(
        spans=tuple(spans),
        spans_message=encode_spans(spans),
        fields=tuple(fields),
        schema=schema,
        schema_message=schema.serialize().to_pybytes(),
        max_batch_metadata=int.from_bytes(batch[len(_CONTINUATION) : _PREFIX], "little"),
    )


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
    # Exactly one batch, even of no rows: a table of none would otherwise write none.
    table = result.rows
    columns = [column.combine_chunks() for column in table.columns]
    batch = pa.RecordBatch.from_arrays(columns, schema=table.schema)
    rows = pa.BufferOutputStream()
    with pa.ipc.new_stream(rows, batch.schema) as writer:
        writer.write_batch(batch)
    out = io.BytesIO()
    write_message(out, encode_spans(result.spans))
    write_message(out, rejects)
    write_message(out, rows.getvalue().to_pybytes())
    return out.getvalue()


def _number(data: bytes, at: int, size: int, *, signed: bool = False) -> int:
    """A little-endian number inside ``data``; one that is not there is unreadable."""
    if at < 0 or at + size > len(data):
        raise _unreadable()
    return int.from_bytes(data[at : at + size], "little", signed=signed)


def _field(data: bytes, table: int, slot: int) -> int:
    """Where a flatbuffer table's field is, or 0 if it is absent.

    These are the rules flatbuffers itself reads a field by, so on any buffer its verifier
    accepts the answer is the one pyarrow will act on.
    """
    vtable = table - _number(data, table, 4, signed=True)
    entry = 4 + 2 * slot
    offset = _number(data, vtable + entry, 2) if entry < _number(data, vtable, 2) else 0
    return table + offset if offset else 0


def _plain_batch(metadata: bytes) -> bool:
    """Whether a message's metadata is an uncompressed record batch with no custom metadata.

    Read before pyarrow parses the message. Decompression would undo the reply's byte bound.
    Custom metadata would too: pyarrow copies every entry, and in a flatbuffer many entries
    may share one string.
    """
    message = _number(metadata, 0, 4)
    kind = _field(metadata, message, _MESSAGE_HEADER_TYPE)
    if not kind or _number(metadata, kind, 1) != _HEADER_RECORD_BATCH:
        return False
    if _field(metadata, message, _MESSAGE_CUSTOM_METADATA):
        return False
    header = _field(metadata, message, _MESSAGE_HEADER)  # pyarrow refuses a batch without one
    batch = header + _number(metadata, header, 4)
    return not _field(metadata, batch, _BATCH_COMPRESSION)


def _read_rows(data: memoryview, expected: Expected, rows: int) -> pa.Table:
    """The rows, read only within what the parent's own schema allows.

    The stream must begin with the parent's own schema message, byte for byte, so the child
    cannot declare a column. The one record batch's metadata may be no longer than the
    parent's own for one row, which bounds its field nodes and buffers by the contract's
    columns; its buffers are views of the reply, not copies. It must hold ``rows`` rows and
    be followed by the end of the stream and nothing else.
    """
    at = len(expected.schema_message)
    if data[:at] != expected.schema_message:
        raise _unreadable()
    if bytes(data[at : at + len(_CONTINUATION)]) != _CONTINUATION:
        raise _unreadable()
    size = int.from_bytes(data[at + len(_CONTINUATION) : at + _PREFIX], "little")
    if size > expected.max_batch_metadata:
        raise _unreadable()
    if not _plain_batch(bytes(data[at + _PREFIX : at + _PREFIX + size])):
        raise _unreadable()
    batch_bytes = pa.py_buffer(bytes(data[at:]))  # one copy, so that its buffers are aligned
    reader = pa.BufferReader(batch_bytes)
    try:
        batch = pa.ipc.read_record_batch(pa.ipc.read_message(reader), expected.schema)
    except (ValueError, TypeError, KeyError, OSError, pa.ArrowException):
        raise _unreadable() from None
    end = at + reader.tell()
    if len(data) - end != len(_END_OF_STREAM) or bytes(data[end:]) != _END_OF_STREAM:
        raise _unreadable()
    if batch.num_rows != rows:
        raise _unreadable()
    return pa.Table.from_batches([batch])


def _take_message(data: memoryview, at: int) -> tuple[memoryview, int]:
    """The message at ``at``, not copied, and where the next one starts."""
    start = at + _LENGTH
    size = int.from_bytes(data[at:start], "big")
    if start > len(data) or size > len(data) - start:
        raise _unreadable()
    return data[start : start + size], start + size


def _span_refusal(claimed: memoryview, chunk_length: int) -> ReasonCode:
    """Why spans that are not the parent's own are refused, named by their first defect.

    The reply is refused either way. This walks the numbers in order and keeps nothing:
    - a span cut short, or a key running past the message, cannot be read:
      ``DECODER_PROTOCOL``;
    - a span that does not start where the last one ended, is empty, or runs past the chunk
      does not tile: ``SPANS_DO_NOT_TILE``, as do spans that end before the chunk does;
    - spans that tile the chunk but are not the parent's: ``DECODER_PROTOCOL``.
    Every step it takes covers at least one chunk byte, so it takes no more steps than the
    chunk has bytes, however long the message.
    """
    at = end = 0
    while at < len(claimed):
        if len(claimed) - at < _SPAN.size:
            return ReasonCode.DECODER_PROTOCOL
        offset, length, key_length = _SPAN.unpack_from(claimed, at)
        at += _SPAN.size + key_length
        if at > len(claimed):
            return ReasonCode.DECODER_PROTOCOL
        if offset != end or not 1 <= length <= chunk_length - end:
            return ReasonCode.SPANS_DO_NOT_TILE
        end += length
    return ReasonCode.DECODER_PROTOCOL if end == chunk_length else ReasonCode.SPANS_DO_NOT_TILE


def _rejects(data: memoryview, fields: Sequence[str]) -> tuple[Reject, ...]:
    found = []
    for index, code, field in _REJECT.iter_unpack(data):
        if code >= len(REJECT_CODES) or field > len(fields):
            raise _unreadable()
        found.append(Reject(index, REJECT_CODES[code], fields[field - 1] if field else None))
    return tuple(found)


def decode_reply(data: bytes | bytearray, expected: Expected) -> DecodeResult:
    """In the parent: the reply to the chunk that ``expected`` was worked out from.

    The reply's spans must be the parent's, byte for byte; they are compared and never turned
    into objects, and the result carries the parent's. The rejects message may be no longer
    than one reject per span, so it cannot make more objects than the chunk has records. The
    rows must be in the parent's own schema, and number the spans less the rejects.

    What is left for the caller: that each reject's index and each row's offset, length and
    native key name a distinct span, and that the rows' data is valid Arrow. The values in a
    row are never checked here.
    """
    view = memoryview(data)
    spans = expected.spans
    claimed, at = _take_message(view, 0)
    if claimed != expected.spans_message:
        raise IngestError(_span_refusal(claimed, sum(span.length for span in spans)))
    rejected, at = _take_message(view, at)
    if len(rejected) > len(spans) * _REJECT.size or len(rejected) % _REJECT.size:
        raise _unreadable()
    row_bytes, at = _take_message(view, at)
    if at != len(data):
        raise _unreadable()
    rejects = _rejects(rejected, expected.fields)
    rows = _read_rows(row_bytes, expected, len(spans) - len(rejects))
    return DecodeResult(rows, spans, rejects)
