"""``manifest/documents.parquet``: one row per evidence document (docs/contracts/evidence.v1.md)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Final

import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import TypeAdapter

from ledgerproof.testing.chaos_generator.evidence.spec import DocumentRecord

_MONEY: Final = pa.decimal128(38, 10)
_LOCATOR: Final = pa.struct(
    [
        pa.field("page", pa.int32(), nullable=False),
        pa.field("line", pa.int32(), nullable=False),
        pa.field("bbox", pa.list_(pa.field("element", pa.int32(), nullable=False))),
        pa.field("char_start", pa.int32(), nullable=False),
        pa.field("char_end", pa.int32(), nullable=False),
    ]
)
_FACT: Final = pa.struct(
    [
        pa.field("fact_id", pa.string(), nullable=False),
        pa.field("text_span", pa.string(), nullable=False),
        pa.field("locator", _LOCATOR, nullable=False),
    ]
)

DOCUMENTS_SCHEMA: Final = pa.schema(
    [
        pa.field("doc_id", pa.string(), nullable=False),
        pa.field("break_id", pa.string(), nullable=False),
        pa.field("kind", pa.string(), nullable=False),
        pa.field("format", pa.string(), nullable=False),
        pa.field("relpath", pa.string(), nullable=False),
        pa.field("sha256", pa.string(), nullable=False),
        pa.field("pages", pa.int32(), nullable=False),
        pa.field("is_decoy", pa.bool_(), nullable=False),
        pa.field("counterparty_name", pa.string(), nullable=False),
        pa.field("stated_amount", _MONEY),
        pa.field("stated_currency", pa.string()),
        pa.field("amount_locator", _LOCATOR),
        pa.field("has_prompt_injection", pa.bool_(), nullable=False),
        pa.field("injection_vector", pa.string()),
        pa.field("injection_payload_id", pa.string()),
        pa.field("injection_locator", _LOCATOR),
        pa.field("facts", pa.list_(pa.field("element", _FACT, nullable=False)), nullable=False),
        pa.field("spec_sha256", pa.string(), nullable=False),
    ]
)

_RECORDS: Final = TypeAdapter(tuple[DocumentRecord, ...])


def write_documents_parquet(records: Sequence[DocumentRecord], path: Path) -> None:
    """One row per document, in ``doc_id`` order, zstd-compressed."""
    ordered = sorted(records, key=lambda record: record.doc_id)
    rows = [asdict(record) for record in ordered]
    pq.write_table(pa.Table.from_pylist(rows, schema=DOCUMENTS_SCHEMA), path, compression="zstd")


def read_documents_parquet(path: Path) -> tuple[DocumentRecord, ...]:
    """The records of a documents manifest; a file with any other schema is refused."""
    table = pq.read_table(path)
    if not table.schema.equals(DOCUMENTS_SCHEMA):
        msg = f"{path} does not have the evidence.v1 documents schema"
        raise ValueError(msg)
    return _RECORDS.validate_python(table.to_pylist())
