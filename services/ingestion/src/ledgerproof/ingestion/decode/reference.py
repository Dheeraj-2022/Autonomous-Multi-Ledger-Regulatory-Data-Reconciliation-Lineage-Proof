"""The Python reference record core: typed decoding, and the commit that runs in the parent.

``decode`` reads hostile bytes and runs in the sandboxed child (``decode.client``). ``commit``
holds the batch key, so it runs in the trusted process only. A record is accepted whole or
rejected whole, by its first failing field in contract order.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Final

import pyarrow as pa

from ledgerproof.ingestion.contract.model import SCALE_SUFFIX, ContractField, SourceContract
from ledgerproof.ingestion.decode.frames import (
    MAX_CHUNK_BYTES,
    MISSING,
    Frame,
    RecordSpan,
    check_tiling,
    split_records,
)
from ledgerproof.ingestion.decode.protocol import DecodeResult, Reject
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.proof.commit import leaf_entry, record_salt
from ledgerproof.ingestion.types import Amount

Value = str | int | Decimal | date | bytes | list[str] | None

_INTEGER: Final = re.compile(rb"-?[0-9]+")
_MAX_INTEGER_TEXT: Final = 128  # checked before int() sees the text
_INT64: Final = range(-(2**63), 2**63)
_DATE: Final = re.compile(rb"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def arrow_schema(contract: SourceContract) -> pa.Schema:
    """The schema of ``DecodeResult.rows``; the parent holds the child to exactly this."""
    types = {"text": pa.string(), "integer": pa.int64(), "date": pa.date32()}
    columns: list[tuple[str, pa.DataType]] = []
    for field in contract.fields:
        if field.type == "amount":
            columns.append((field.name, pa.decimal128(38, 0)))
            columns.append((field.name + SCALE_SUFFIX, pa.int8()))
        else:
            columns.append((field.name, types[field.type]))
    columns += [
        ("_lp_offset", pa.int64()),
        ("_lp_length", pa.int64()),
        ("_lp_native_key", pa.binary()),
        ("_lp_missing", pa.list_(pa.string())),
    ]
    return pa.schema(columns)


class _RefusedError(Exception):
    def __init__(self, code: ReasonCode, field: str | None) -> None:
        self.code = code
        self.field = field


def _text(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise IngestError(ReasonCode.TEXT_NOT_UTF8) from None


def _integer(raw: bytes) -> int:
    if len(raw) <= _MAX_INTEGER_TEXT and _INTEGER.fullmatch(raw):
        number = int(raw)
        if number in _INT64:
            return number
    raise IngestError(ReasonCode.VALUE_UNPARSEABLE)


def _date(raw: bytes) -> date:
    if _DATE.fullmatch(raw):
        try:
            return date.fromisoformat(raw.decode("ascii"))
        except ValueError:
            pass
    raise IngestError(ReasonCode.VALUE_UNPARSEABLE)


def _amount(raw: bytes, field: ContractField, currency: object) -> Amount:
    if not isinstance(currency, bytes) or not currency.isascii():
        raise IngestError(ReasonCode.CURRENCY_MALFORMED)
    # A non-ASCII figure becomes characters the amount pattern refuses.
    text = raw.decode("ascii", errors="replace")
    return Amount.from_text(text, currency.decode("ascii"), field.scale)


def _row(frame: Frame, contract: SourceContract) -> dict[str, Value]:
    if len(frame.columns) != len(contract.fields):
        raise _RefusedError(ReasonCode.COLUMN_COUNT_MISMATCH, None)
    cells = {f.name: cell for f, cell in zip(contract.fields, frame.columns, strict=True)}
    row: dict[str, Value] = {}
    missing: list[str] = []
    for field in contract.fields:
        cell = cells[field.name]
        if not isinstance(cell, bytes):
            if not field.nullable:
                code = ReasonCode.FIELD_MISSING if cell is MISSING else ReasonCode.NULL_NOT_ALLOWED
                raise _RefusedError(code, field.name)
            if cell is MISSING:
                missing.append(field.name)
            row[field.name] = None
            if field.type == "amount":
                row[field.name + SCALE_SUFFIX] = None
            continue
        try:
            if field.type == "text":
                row[field.name] = _text(cell)
            elif field.type == "integer":
                row[field.name] = _integer(cell)
            elif field.type == "date":
                row[field.name] = _date(cell)
            else:
                amount = _amount(cell, field, cells[field.currency_field or ""])
                row[field.name] = Decimal(amount.unscaled)
                row[field.name + SCALE_SUFFIX] = amount.scale
        except IngestError as error:
            raise _RefusedError(error.code, field.name) from None
    row["_lp_missing"] = missing
    return row


def commit_entries(
    chunk: bytes, spans: Sequence[RecordSpan], k_batch: bytes, start: int, schema: str
) -> list[bytes]:
    """``RecordCore.commit``: span ``j`` is the record at position ``start + j``."""
    check_tiling(spans, len(chunk))
    return [
        leaf_entry(
            record_salt(k_batch, pos),
            pos,
            span.native_key,
            schema,
            chunk[span.offset : span.offset + span.length],
        )
        for pos, span in enumerate(spans, start)
    ]


class ReferenceRecordCore:
    """``RecordCore`` in this process."""

    def decode(self, chunk: bytes, contract: SourceContract) -> DecodeResult:
        if len(chunk) > MAX_CHUNK_BYTES:
            raise IngestError(ReasonCode.DECODER_OVERSIZE)
        schema = arrow_schema(contract)
        columns: dict[str, list[Value]] = {name: [] for name in schema.names}
        spans: list[RecordSpan] = []
        rejects: list[Reject] = []
        records = split_records(chunk, len(contract.fields), contract.key_positions)
        for index, (span, frame) in enumerate(records):
            spans.append(span)
            try:
                if frame is None:
                    raise _RefusedError(ReasonCode.FRAME_MALFORMED, None)
                row = _row(frame, contract)
            except _RefusedError as refused:
                rejects.append(Reject(index, refused.code, refused.field))
                continue
            row["_lp_offset"] = span.offset
            row["_lp_length"] = span.length
            row["_lp_native_key"] = span.native_key
            for name, values in columns.items():
                values.append(row[name])
        arrays = [pa.array(columns[f.name], f.type) for f in schema]
        rows = pa.Table.from_arrays(arrays, schema=schema)
        return DecodeResult(rows, tuple(spans), tuple(rejects))

    def commit(
        self, chunk: bytes, spans: Sequence[RecordSpan], k_batch: bytes, start: int, schema: str
    ) -> list[bytes]:
        return commit_entries(chunk, spans, k_batch, start, schema)
