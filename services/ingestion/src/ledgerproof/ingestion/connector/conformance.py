"""The checks any connector must pass (the start of E6). It reads; it never writes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from ledgerproof.ingestion.connector import base
from ledgerproof.ingestion.decode.frames import iter_frames, native_key
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.types import ObjectName

_SMALL_PAGE: Final = 2
_LARGE_PAGE: Final = 1000
_MAX_PAGES: Final = 10_000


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

    def read(limit: int, after: bytes | None) -> tuple[bytes, list[bytes]]:
        data, keys = bytearray(), list[bytes]()
        for _ in range(_MAX_PAGES):
            chunk = source.read_chunk(obj, cut, after, limit)
            if not chunk.native_keys:
                _require(not chunk.data, "keys")
                return bytes(data), keys
            frames = list(iter_frames(chunk.data))
            _require(len(frames) == len(chunk.native_keys) <= limit, "keys")
            for frame, key in zip(frames, chunk.native_keys, strict=True):
                _require(len(frame.columns) == len(names), "keys")
                _require(native_key(frame, positions) == key, "keys")
            keys += chunk.native_keys
            _require(len(set(keys)) == len(keys), "keys")
            data += chunk.data
            after = chunk.native_keys[-1]
        raise IngestError(ReasonCode.CONNECTOR_NONCONFORMANT, check="paging")

    data, keys = read(_LARGE_PAGE, None)
    # The same bytes whatever the page size and wherever a reader starts again.
    _require(read(_SMALL_PAGE, None) == (data, keys), "restart")
    if keys:
        middle = len(keys) // 2
        start = list(iter_frames(data))[middle]
        rest = data[start.offset + start.length :]
        _require(read(_LARGE_PAGE, keys[middle]) == (rest, keys[middle + 1 :]), "restart")
    _require(source.control_totals(obj, cut) == source.control_totals(obj, cut), "totals")
    return len(keys)
