"""The ground-truth manifest: ``manifest/breaks.parquet`` and ``manifest/summary.json``.

Format: docs/contracts/manifest.v1.md. Money is ``decimal128(38, 10)``; a value that does
not fit exactly raises instead of being rounded. The files hold no timestamp, so one
``(seed, rows, config)`` always gives the same bytes on one lockfile.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Final

import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import TypeAdapter

from ledgerproof.core.canonical import CanonicalValue, canonical_bytes
from ledgerproof.core.taxonomy import BreakSubtype, KeyKind
from ledgerproof.testing.chaos_generator.fees import divide_round_half_even
from ledgerproof.testing.chaos_generator.inject.record import BreakRecord

_MONEY: Final = pa.decimal128(38, 10)
_REFS: Final = pa.list_(pa.field("element", pa.string(), nullable=False))
#: Rates in the summary: decimal strings with 6 places, rounded half-even.
RATE_PLACES: Final = 6

_FINDING: Final = pa.struct(
    [
        pa.field("check_id", pa.string(), nullable=False),
        pa.field("category", pa.string(), nullable=False),
        pa.field("subtype", pa.string(), nullable=False),
        pa.field("delta_amount", _MONEY),
        pa.field("delta_currency", pa.string()),
        pa.field("delta_days", pa.int32()),
        pa.field("fx_snapshot_id", pa.string()),
    ]
)

BREAKS_SCHEMA: Final = pa.schema(
    [
        pa.field("break_id", pa.string(), nullable=False),
        pa.field("break_key", pa.string(), nullable=False),
        pa.field("key_kind", pa.string(), nullable=False),
        pa.field("category", pa.string(), nullable=False),
        pa.field("subtype", pa.string(), nullable=False),
        pa.field("batch_id", pa.string()),
        pa.field("valid_date", pa.date32(), nullable=False),
        pa.field("gateway_txn_ids", _REFS, nullable=False),
        pa.field("bank_line_refs", _REFS, nullable=False),
        pa.field("gl_line_refs", _REFS, nullable=False),
        pa.field("delta_amount", _MONEY),
        pa.field("delta_currency", pa.string()),
        pa.field("delta_days", pa.int32()),
        pa.field("fx_snapshot_id", pa.string()),
        pa.field(
            "contributing_findings",
            pa.list_(pa.field("element", _FINDING, nullable=False)),
            nullable=False,
        ),
        pa.field("exposure_amount", _MONEY, nullable=False),
        pa.field("exposure_currency", pa.string(), nullable=False),
        pa.field("touched_refs", _REFS, nullable=False),
        pa.field("root_cause_text", pa.string(), nullable=False),
        pa.field("injection_params", pa.string(), nullable=False),
        pa.field("evidence_doc_ids", _REFS, nullable=False),
    ]
)

_RECORDS: Final = TypeAdapter(tuple[BreakRecord, ...])


@dataclass(frozen=True, slots=True)
class RunTotals:
    """What the rates in the summary are relative to."""

    gateway_rows: int
    batches: int


def write_breaks_parquet(records: Sequence[BreakRecord], path: Path) -> None:
    """One row per break, in ``break_id`` order, zstd-compressed."""
    ordered = sorted(records, key=lambda record: record.break_id)
    table = pa.Table.from_pylist([asdict(record) for record in ordered], schema=BREAKS_SCHEMA)
    pq.write_table(table, path, compression="zstd")


def read_breaks_parquet(path: Path) -> tuple[BreakRecord, ...]:
    """The records of a manifest; a file with any other schema is refused."""
    table = pq.read_table(path)
    if not table.schema.equals(BREAKS_SCHEMA):
        msg = f"{path} does not have the manifest.v1 breaks schema"
        raise ValueError(msg)
    return _RECORDS.validate_python(table.to_pylist())


def _rate(part: int, whole: int) -> str:
    return f"{divide_round_half_even(Decimal(part), Decimal(whole), RATE_PLACES):f}"


def summarize(records: Sequence[BreakRecord], totals: RunTotals) -> dict[str, CanonicalValue]:
    """Amendment A3: the event rate is break events over gateway rows."""
    touched = {ref for r in records for ref in r.touched_refs if ref.startswith("GTX")}
    broken = sum(1 for record in records if record.key_kind is KeyKind.BATCH)
    counts = Counter(record.subtype for record in records)
    return {
        "break_events": len(records),
        "gateway_rows": totals.gateway_rows,
        "event_rate": _rate(len(records), totals.gateway_rows),
        "gateway_rows_touched": len(touched),
        "rows_touched_rate": _rate(len(touched), totals.gateway_rows),
        "batches_total": totals.batches,
        "batches_broken": broken,
        "broken_batch_fraction": _rate(broken, totals.batches),
        "per_subtype": {subtype.value: counts[subtype] for subtype in BreakSubtype},
    }


def write_summary(records: Sequence[BreakRecord], totals: RunTotals, path: Path) -> None:
    path.write_bytes(canonical_bytes(summarize(records, totals)) + b"\n")
