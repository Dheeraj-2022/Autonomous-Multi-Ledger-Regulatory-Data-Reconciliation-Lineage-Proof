"""A small in-memory connector, and the connector host that serves it in a child process.

Not a mock: what the tests exercise is the host, its client and the conformance checks. The
``mode`` in the configuration makes the connector misbehave in one way.
"""

from __future__ import annotations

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
_ROWS = [(f"k{number:02d}".encode(), b"1.10" if number % 2 else None) for number in range(9)]


class RowsConnector:
    def __init__(self, config: str) -> None:
        self.mode = str(json.loads(config).get("mode", "ok"))
        self.live: set[str] = set()
        self.taken = 0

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
        return base.Health(ok=self.mode != "unhealthy", server_version=f"env={len(os.environ)}")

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
        return base.Cut(kind="test", value=value, strength=CutStrength.SNAPSHOT, holder="0")

    def read_chunk(
        self, obj: ObjectName, cut: base.Cut, after: bytes | None, limit: int
    ) -> base.RawChunk:
        if cut.value not in self.live and self.mode != "never_lost":
            raise IngestError(ReasonCode.CUT_LOST, object=obj)
        records: list[bytes] = []
        keys: list[bytes] = []
        for key, value in _ROWS:
            record = encode_frame([key, value])
            (frame,) = iter_frames(record)
            found = native_key(frame, (0,))
            if (after is not None and found <= after) or len(keys) == limit:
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

    def close_status(self, scope: base.CloseScope) -> base.CloseStatus:
        return base.CloseStatus(status="CLOSED", close_epoch=1)

    def release_cut(self, cut: base.Cut) -> None:
        self.live.discard(cut.value)


def load(factory: str) -> host.ConnectorFactory:
    if factory != FACTORY:
        raise IngestError(ReasonCode.SOURCE_REQUEST_INVALID)
    return RowsConnector


if __name__ == "__main__":
    sys.exit(host.main(load=load))
