"""``raw-frame/1``: a SQL record's column values, framed before any decoding (ADR-0009).

``docs/contracts/raw-frame.v1.md`` is the format. These are the bytes a record's commitment
covers, so they cannot change without a ``/2``. The input is hostile: ``iter_frames`` raises
``IngestError`` and nothing else.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Final

from ledgerproof.ingestion.errors import IngestError, ReasonCode

MAX_FRAME_BYTES: Final = 16 * 1024 * 1024  # one record, its length prefix included
MAX_CHUNK_BYTES: Final = 64 * 1024 * 1024
_MAX_COLUMNS: Final = 0xFFFF
_LENGTH: Final = 4
_COUNT: Final = 2
_NULL: Final = 0
_VALUE: Final = 1
_MISSING: Final = 2


class Missing(Enum):
    """The source returned no such column, which is not the same as null."""

    MISSING = "MISSING"


MISSING: Final = Missing.MISSING
Column = bytes | None | Missing


@dataclass(frozen=True, slots=True, repr=False)
class Frame:
    """One record and where it sits in its chunk."""

    offset: int
    length: int
    columns: tuple[Column, ...]

    def __repr__(self) -> str:
        """Never the values: this text reaches logs and errors. ``str`` uses it too."""
        return f"Frame(offset={self.offset}, length={self.length}, columns={len(self.columns)})"


@dataclass(frozen=True, slots=True, repr=False)
class RecordSpan:
    """The bytes of one record, or of a chunk's unreadable remainder, and its native key."""

    offset: int
    length: int
    native_key: bytes

    def __repr__(self) -> str:
        key = len(self.native_key)
        return f"RecordSpan(offset={self.offset}, length={self.length}, key_bytes={key})"


def _malformed() -> IngestError:
    return IngestError(ReasonCode.FRAME_MALFORMED)


def _entry(column: Column) -> bytes:
    if column is None:
        return bytes([_NULL])
    if column is MISSING:
        return bytes([_MISSING])
    if len(column) > MAX_FRAME_BYTES:
        raise _malformed()
    return bytes([_VALUE]) + len(column).to_bytes(_LENGTH, "big") + column


def encode_frame(columns: Sequence[Column]) -> bytes:
    if len(columns) > _MAX_COLUMNS:
        raise _malformed()
    body = len(columns).to_bytes(_COUNT, "big") + b"".join(_entry(c) for c in columns)
    if _LENGTH + len(body) > MAX_FRAME_BYTES:
        raise _malformed()
    return len(body).to_bytes(_LENGTH, "big") + body


def _take(body: bytes, start: int, size: int) -> bytes:
    if size > len(body) - start:
        raise _malformed()
    return body[start : start + size]


def _columns(body: bytes) -> tuple[Column, ...]:
    """The entries of one body, which they must fill exactly."""
    count = int.from_bytes(_take(body, 0, _COUNT), "big")
    position = _COUNT
    columns: list[Column] = []
    for _ in range(count):
        tag = _take(body, position, 1)[0]
        position += 1
        if tag == _NULL:
            columns.append(None)
        elif tag == _MISSING:
            columns.append(MISSING)
        elif tag == _VALUE:
            size = int.from_bytes(_take(body, position, _LENGTH), "big")
            position += _LENGTH
            columns.append(_take(body, position, size))
            position += size
        else:
            raise _malformed()
    if position != len(body):
        raise _malformed()
    return tuple(columns)


def iter_frames(data: bytes) -> Iterator[Frame]:
    """The records of a chunk, in order. Raises at the first malformed one."""
    if len(data) > MAX_CHUNK_BYTES:
        raise _malformed()
    offset = 0
    while offset < len(data):
        size = int.from_bytes(_take(data, offset, _LENGTH), "big")
        if _LENGTH + size > MAX_FRAME_BYTES:
            raise _malformed()
        columns = _columns(_take(data, offset + _LENGTH, size))
        yield Frame(offset, _LENGTH + size, columns)
        offset += _LENGTH + size


def native_key(frame: Frame, key_positions: Sequence[int]) -> bytes:
    """The key columns' entries, in contract key order (ADR-0009)."""
    return b"".join(_entry(frame.columns[position]) for position in key_positions)


def split_records(
    chunk: bytes, column_count: int, key_positions: Sequence[int]
) -> Iterator[tuple[RecordSpan, Frame | None]]:
    """Every byte of a chunk as spans: one per record, then any unreadable remainder.

    A record with the wrong column count has no native key. The remainder, from the first
    malformed record on, has neither a key nor a frame.
    """
    end = 0
    try:
        for frame in iter_frames(chunk):
            key = native_key(frame, key_positions) if len(frame.columns) == column_count else b""
            yield RecordSpan(frame.offset, frame.length, key), frame
            end = frame.offset + frame.length
    except IngestError:
        yield RecordSpan(end, len(chunk) - end, b""), None


def check_tiling(spans: Sequence[RecordSpan], chunk_length: int) -> None:
    """The spans, in the order given, cover the chunk exactly: no gap, overlap or empty span."""
    end = 0
    for span in spans:
        if span.offset != end or span.length < 1:
            raise IngestError(ReasonCode.SPANS_DO_NOT_TILE)
        end += span.length
    if end != chunk_length:
        raise IngestError(ReasonCode.SPANS_DO_NOT_TILE)
