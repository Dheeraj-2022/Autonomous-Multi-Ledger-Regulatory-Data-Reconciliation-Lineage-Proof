"""A small in-memory connector, and the connector host that serves it in a child process.

Not a mock: what the tests exercise is the host, its client and the conformance checks. The
``mode`` in the configuration makes the connector misbehave in one way.
"""

from __future__ import annotations

import bisect
import json
import os
import sys
import time

from ledgerproof.ingestion.connector import base, host
from ledgerproof.ingestion.decode.frames import encode_frame, iter_frames, native_key
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.states import CutStrength, Independence
from ledgerproof.ingestion.types import ObjectName

FACTORY = "test:rows"
_SMALL_PAGE = 2  # conformance's small page: the defects below show only there


def _rows(count: int) -> list[tuple[bytes, bytes | None]]:
    width = max(2, len(str(count - 1)))
    return [(f"k{n:0{width}d}".encode(), b"1.10" if n % 2 else None) for n in range(count)]


class RowsConnector:
    def __init__(self, config: str) -> None:
        settings = json.loads(config)
        self.mode = str(settings.get("mode", "ok"))
        self.rows = _rows(int(settings.get("rows", 9)))
        self.records = [encode_frame([key, value]) for key, value in self.rows]
        self.keys = [native_key(next(iter_frames(r)), (0,)) for r in self.records]
        assert self.keys == sorted(self.keys)  # a sound connector pages in key order
        self.live: set[str] = set()
        self.taken = 0
        self.reads = 0
        self.small_pages = 0

    def capabilities(self) -> base.Capabilities:
        return base.Capabilities(
            connector="test-rows",
            version="1",
            objects=(ObjectName("rows"),),
            cut_strength=CutStrength.SNAPSHOT,
        )

    def health(self) -> base.Health:
        if self.mode == "die":
            os._exit(3)
        if self.mode == "hang":
            time.sleep(600)
        if self.mode == "boom":
            raise RuntimeError("row value 1.10 and password hunter2")
        if self.mode == "typed":
            raise IngestError(ReasonCode.SOURCE_TIMEOUT, object="rows")
        # A stray print must not reach the protocol stream.
        print("noise")  # noqa: T201
        return base.Health(ok=self.mode != "unhealthy", server_version=",".join(sorted(os.environ)))

    def check_read_only(self) -> base.ReadOnlyEvidence:
        return base.ReadOnlyEvidence(role="reader", checks=("none",))

    def describe(self, obj: ObjectName) -> base.SchemaDescription:
        columns = tuple(
            base.SchemaColumn(name=name, source_type="text", nullable=name == "v")
            for name in ("k", "v")
        )
        return base.SchemaDescription(object=obj, columns=columns, native_key=("k",))

    def acquire_cut(self) -> base.Cut:
        self.taken += 1
        value = f"cut-{self.taken}"
        self.live.add(value)
        return base.Cut(kind="test", value=value, strength=CutStrength.SNAPSHOT)

    def read_chunk(
        self,
        obj: ObjectName,
        cut: base.Cut,
        after: bytes | None,
        limit: int,
        *,
        max_bytes: int = base.CHUNK_BYTES,
    ) -> base.RawChunk:
        if cut.value not in self.live and self.mode != "never_lost":
            raise IngestError(ReasonCode.CUT_LOST, object=obj)
        self.reads += 1
        small = limit == _SMALL_PAGE
        self.small_pages += small
        if self.mode == "small_pages_end_early" and small and self.small_pages > 3:
            return base.RawChunk(data=b"", native_keys=())
        records: list[bytes] = []
        keys: list[bytes] = []
        skip = self.mode == "small_restart_skips" and small and after is not None
        start = 0 if after is None else bisect.bisect_right(self.keys, after)
        for index in range(start, len(self.records)):
            key, record, found = self.rows[index][0], self.records[index], self.keys[index]
            size = sum(map(len, records)) + len(record)
            if len(keys) == limit:
                break
            if records and size > max_bytes and self.mode != "ignores_max_bytes":
                break
            if skip:  # an off-by-one on resuming: the first record after ``after`` is lost
                skip = False
                continue
            if self.mode == "repeats" and keys:
                found = keys[-1]
            if self.mode == "wrong_key":
                found = found + b"x"
            if self.mode == "restart_differs" and after is not None:
                record = encode_frame([key, b"other"])
            records.append(record)
            keys.append(found)
        return base.RawChunk(data=b"".join(records), native_keys=tuple(keys))

    def control_totals(self, obj: ObjectName, cut: base.Cut) -> tuple[base.ControlTotal, ...]:
        return (
            base.ControlTotal(
                total_name="line_count",
                independence=Independence.SOURCE_AGGREGATE,
                legal_entity="E",
                ledger="L",
                period="2026-01",
                currency=None,
                unscaled=10**45,
                scale=0,
            ),
        )

    def close_status(self, scope: base.CloseScope, cut: base.Cut | None = None) -> base.CloseStatus:
        return base.CloseStatus(status="CLOSED", close_epoch=1 if cut is None else 2)

    def release_cut(self, cut: base.Cut) -> None:
        self.live.discard(cut.value)


def load(factory: str) -> host.ConnectorFactory:
    if factory != FACTORY:
        raise IngestError(ReasonCode.SOURCE_REQUEST_INVALID)
    return RowsConnector


if __name__ == "__main__":
    sys.exit(host.main(load=load))
