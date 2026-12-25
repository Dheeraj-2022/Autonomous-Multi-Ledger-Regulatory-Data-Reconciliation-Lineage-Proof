"""The record core's interface, and the messages between the parent and the decoder child.

A message is a ``u32be`` length and that many bytes. A request is a canonical-JSON header and
the chunk; a reply is a canonical-JSON header and the rows as an Arrow IPC stream. Each side
reads the other's messages as untrusted input.
"""

from __future__ import annotations

import io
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
_HEADER_LISTS: Final = 2  # spans and rejects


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


class _Span(_Header):
    offset: int
    length: int
    native_key: str


class _Reject(_Header):
    index: int
    code: str
    field: str | None


class _Reply(_Header):
    status: Literal["ok"]
    spans: list[_Span]
    rejects: list[_Reject]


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


def encode_reply(result: DecodeResult) -> bytes:
    header: dict[str, CanonicalValue] = {
        "status": "ok",
        "spans": [
            {"offset": s.offset, "length": s.length, "native_key": s.native_key.hex()}
            for s in result.spans
        ],
        "rejects": [
            {"index": r.index, "code": r.code.value, "field": r.field} for r in result.rejects
        ],
    }
    rows = pa.BufferOutputStream()
    with pa.ipc.new_stream(rows, result.rows.schema) as writer:
        writer.write_table(result.rows)
    out = io.BytesIO()
    write_message(out, canonical_bytes(header))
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


def _claims_too_much(data: bytes | bytearray, start: int, end: int, records: int) -> bool:
    """Whether the header in ``data[start:end]`` holds more than ``records`` allow.

    Counted in place, so nothing is built. An honest header has at most one span and one
    reject per record, and no backslash. Every value the parser could build beyond the first
    in its container needs a comma, and every container a bracket, so these counts bound it
    whatever shape the header has.
    """

    def count(token: bytes) -> int:
        return data.count(token, start, end)

    return (
        count(b"\\") > 0
        or count(b"[") > _HEADER_LISTS
        or count(b"{") > 1 + 2 * records
        or count(b",") > 2 + 6 * records
        or count(b'"offset"') > records
        or count(b'"index"') > records
    )


def decode_reply(
    data: bytes | bytearray, *, max_header_bytes: int, max_records: int
) -> DecodeResult:
    """In the parent: parsed only. The caller still has to check every claim in it.

    A parsed header costs many times its bytes. So one that is larger than an honest reply to
    this chunk could be, or claims more spans or rejects than the chunk has records, is
    refused before it is parsed.
    """
    header_end = _LENGTH + int.from_bytes(data[:_LENGTH], "big")
    if header_end - _LENGTH > max_header_bytes or header_end > len(data):
        raise _unreadable()
    if _claims_too_much(data, _LENGTH, header_end, max_records):
        raise _unreadable()
    stream = io.BytesIO(data)
    header_bytes = read_message(stream, max_header_bytes)
    row_bytes = read_message(stream, len(data))
    if stream.read(1):
        raise _unreadable()
    try:
        header = _Reply.model_validate_json(header_bytes)
        spans = tuple(
            RecordSpan(s.offset, s.length, bytes.fromhex(s.native_key)) for s in header.spans
        )
        rejects = tuple(Reject(r.index, ReasonCode(r.code), r.field) for r in header.rejects)
        rows = _read_rows(row_bytes)
    except (ValueError, TypeError, KeyError, OSError, pa.ArrowException):
        raise _unreadable() from None
    return DecodeResult(rows, spans, rejects)
