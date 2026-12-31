"""The checks any connector must pass (the start of E6). It reads; it never writes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from ledgerproof.ingestion.connector import base
from ledgerproof.ingestion.decode.frames import iter_frames, native_key
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.types import ObjectName

__all__ = ["SMALL_SAMPLE_PAGES", "ConformanceReport", "run"]

_SMALL_PAGE: Final = 2
_LARGE_PAGE: Final = 1000
_MAX_PAGES: Final = 10_000  # large pages: up to 10M records an object
# Small pages cost one source round trip each, so they sample a bounded stretch from the start
# and from the middle instead of the whole object: every page boundary they cross is checked
# against the large-page read, and the whole check fits in one cut on any object size.
SMALL_SAMPLE_PAGES: Final = 200


@dataclass(frozen=True, slots=True)
class ConformanceReport:
    records: dict[ObjectName, int]


def run(connector_factory: Callable[[], base.SourceConnector]) -> ConformanceReport:
    """Raises ``CONNECTOR_NONCONFORMANT`` naming the first check that failed."""
    source = connector_factory()
    capabilities = source.capabilities()
    _require(source.health().ok, "health")
    source.check_read_only()
    cut = source.acquire_cut()
    records: dict[ObjectName, int] = {}
    try:
        _require(cut.strength is capabilities.cut_strength, "cut")
        for obj in capabilities.objects:
            records[obj] = _check_object(source, obj, cut)
    finally:
        source.release_cut(cut)
    if capabilities.objects:
        try:
            source.read_chunk(capabilities.objects[0], cut, None, 1)
        except IngestError as error:
            _require(error.code is ReasonCode.CUT_LOST, "release")
        else:
            _require(False, "release")
    return ConformanceReport(records)


def _require(holds: bool, check: str) -> None:
    if not holds:
        raise IngestError(ReasonCode.CONNECTOR_NONCONFORMANT, check=check)


def _check_object(source: base.SourceConnector, obj: ObjectName, cut: base.Cut) -> int:
    description = source.describe(obj)
    names = [column.name for column in description.columns]
    positions = [names.index(key) for key in description.native_key]

    def read(limit: int, after: bytes | None, calls: int) -> tuple[bytes, list[bytes], bool]:
        """At most ``calls`` reads; the flag says the source answered that it had ended."""
        data, keys = bytearray(), list[bytes]()
        for _ in range(calls):
            chunk = source.read_chunk(obj, cut, after, limit)
            if not chunk.native_keys:
                _require(not chunk.data, "keys")
                return bytes(data), keys, True
            frames = list(iter_frames(chunk.data))
            _require(len(frames) == len(chunk.native_keys) <= limit, "keys")
            for frame, key in zip(frames, chunk.native_keys, strict=True):
                _require(len(frame.columns) == len(names), "keys")
                _require(native_key(frame, positions) == key, "keys")
            keys += chunk.native_keys
            _require(len(set(keys)) == len(keys), "keys")
            data += chunk.data
            after = chunk.native_keys[-1]
        return bytes(data), keys, False

    whole, keys, ended = read(_LARGE_PAGE, None, _MAX_PAGES + 1)  # the last call sees the end
    _require(ended, "paging")
    ends = [frame.offset + frame.length for frame in iter_frames(whole)]

    def same_from(start: int, got: tuple[bytes, list[bytes], bool]) -> bool:
        """``got`` holds exactly the large read's records from ``start``: all of them if the
        source said it had ended, else as many as it returned."""
        data, got_keys, got_ended = got
        stop = len(keys) if got_ended else start + len(got_keys)
        first = ends[start - 1] if start else 0
        last = ends[stop - 1] if stop else 0
        return got_keys == keys[start:stop] and data == whole[first:last]

    if keys:  # a reader with little room still gets a record, and no more than fits
        narrow = source.read_chunk(obj, cut, None, _LARGE_PAGE, max_bytes=1)
        _require(list(narrow.native_keys) == keys[:1], "bytes")
    # The same bytes whatever the page size and wherever a reader starts again.
    _require(same_from(0, read(_SMALL_PAGE, None, SMALL_SAMPLE_PAGES)), "restart")
    if keys:
        middle = len(keys) // 2
        after = keys[middle]
        rest = read(_LARGE_PAGE, after, _MAX_PAGES + 1)
        _require(rest[2] and same_from(middle + 1, rest), "restart")
        _require(same_from(middle + 1, read(_SMALL_PAGE, after, SMALL_SAMPLE_PAGES)), "restart")
    _require(source.control_totals(obj, cut) == source.control_totals(obj, cut), "totals")
    return len(keys)
