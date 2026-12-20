"""Read manifest/breaks.parquet and manifest/documents.parquet with our own reader.

The API may not import the generator (``prod-no-testing``), so, like lp-verify, it reads
the parquet directly and checks every row against the contract and the core taxonomy.
Money stays ``Decimal`` from ``decimal128(38,10)`` until it becomes an exact string.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import ValidationError

from ledgerproof.api.errors import ArtifactMalformedError
from ledgerproof.api.models.breaks import BreakDetail, BreakFacets, BreakSummary, Finding, RefCounts
from ledgerproof.api.models.documents import (
    DocumentDetail,
    DocumentFacets,
    DocumentSummary,
    Fact,
    Locator,
)
from ledgerproof.api.readers.money import money_or_none
from ledgerproof.core.taxonomy import SUBTYPE_CATEGORY, BreakCategory, BreakSubtype, KeyKind

BREAKS: Final = "manifest/breaks.parquet"
DOCUMENTS: Final = "manifest/documents.parquet"


@dataclass(frozen=True, slots=True)
class Breaks:
    rows: tuple[BreakDetail, ...]
    by_id: Mapping[str, BreakDetail]


@dataclass(frozen=True, slots=True)
class Documents:
    rows: tuple[DocumentDetail, ...]
    by_id: Mapping[str, DocumentDetail]


def _table(data: bytes, rel: str) -> list[dict[str, object]]:
    try:
        rows: list[dict[str, object]] = pq.read_table(pa.BufferReader(data)).to_pylist()
    except (pa.ArrowException, OSError) as exc:
        msg = f"{rel} is not readable parquet"
        raise ArtifactMalformedError(msg, str(exc)) from exc
    return rows


def _money(value: object, currency: object) -> object:
    if value is not None and not isinstance(value, Decimal):
        msg = f"money column holds {type(value).__name__}, not decimal128"
        raise ValueError(msg)
    if currency is not None and not isinstance(currency, str):
        msg = "currency column is not a string"
        raise ValueError(msg)
    return money_or_none(value, currency)


def _list(value: object) -> Sequence[object]:
    if not isinstance(value, list):
        msg = "expected a list column"
        raise ValueError(msg)
    return value


def _break(row: Mapping[str, object], golden_ids: Mapping[str, str]) -> BreakDetail:
    findings = [
        Finding.model_validate(
            {
                "check_id": f["check_id"],
                "category": f["category"],
                "subtype": f["subtype"],
                "delta": _money(f["delta_amount"], f["delta_currency"]),
                "delta_days": f["delta_days"],
                "fx_snapshot_id": f["fx_snapshot_id"],
            }
        )
        for f in _list(row["contributing_findings"])
        if isinstance(f, dict)
    ]
    gateway = tuple(str(x) for x in _list(row["gateway_txn_ids"]))
    bank = tuple(str(x) for x in _list(row["bank_line_refs"]))
    gl = tuple(str(x) for x in _list(row["gl_line_refs"]))
    docs = tuple(str(x) for x in _list(row["evidence_doc_ids"]))
    detail = BreakDetail.model_validate(
        {
            "break_id": row["break_id"],
            "break_key": row["break_key"],
            "key_kind": row["key_kind"],
            "category": row["category"],
            "subtype": row["subtype"],
            "batch_id": row["batch_id"],
            "valid_date": row["valid_date"],
            "delta": _money(row["delta_amount"], row["delta_currency"]),
            "delta_days": row["delta_days"],
            "exposure": _money(row["exposure_amount"], row["exposure_currency"]),
            "ref_counts": RefCounts(gateway=len(gateway), bank=len(bank), gl=len(gl)),
            "evidence_doc_count": len(docs),
            "golden_id": golden_ids.get(str(row["break_key"])),
            "gateway_txn_ids": gateway,
            "bank_line_refs": bank,
            "gl_line_refs": gl,
            "fx_snapshot_id": row["fx_snapshot_id"],
            "contributing_findings": tuple(findings),
            "touched_refs_total": len(_list(row["touched_refs"])),
            "root_cause_text": row["root_cause_text"],
            "injection_params": row["injection_params"],
            "evidence_doc_ids": docs,
        }
    )
    if SUBTYPE_CATEGORY[detail.subtype] != detail.category:
        msg = f"{detail.break_id}: category {detail.category} is not {detail.subtype}'s"
        raise ValueError(msg)
    if len(findings) != len(_list(row["contributing_findings"])):
        msg = f"{detail.break_id}: a contributing finding is not a struct"
        raise ValueError(msg)
    return detail


def parse_breaks(data: bytes, golden_ids: Mapping[str, str]) -> Breaks:
    """``golden_ids`` maps break_key to golden_id, and is empty unless this run is the
    golden set's source dataset."""
    try:
        rows = tuple(_break(row, golden_ids) for row in _table(data, BREAKS))
    except (KeyError, ValueError, ValidationError) as exc:
        msg = f"{BREAKS} breaks manifest.v1"
        raise ArtifactMalformedError(msg, str(exc)) from exc
    return Breaks(rows=rows, by_id={r.break_id: r for r in rows})


def break_facets(rows: Sequence[BreakSummary]) -> BreakFacets:
    by_category = dict.fromkeys(BreakCategory, 0)
    by_subtype = dict.fromkeys(BreakSubtype, 0)
    by_kind = dict.fromkeys(KeyKind, 0)
    for row in rows:
        by_category[row.category] += 1
        by_subtype[row.subtype] += 1
        by_kind[row.key_kind] += 1
    return BreakFacets(by_category=by_category, by_subtype=by_subtype, by_key_kind=by_kind)


def summary(detail: BreakDetail) -> BreakSummary:
    return BreakSummary.model_validate(detail.model_dump(include=set(BreakSummary.model_fields)))


def break_matches(detail: BreakDetail, needle: str) -> bool:
    lowered = needle.lower()
    fields = (detail.break_id, detail.break_key, detail.batch_id or "")
    if any(lowered in f.lower() for f in fields):
        return True
    refs = (*detail.gateway_txn_ids, *detail.bank_line_refs, *detail.gl_line_refs)
    return any(lowered in ref.lower() for ref in refs)


def _locator(value: object) -> Locator | None:
    return None if value is None else Locator.model_validate(value)


def _document(row: Mapping[str, object]) -> DocumentDetail:
    facts = tuple(
        Fact(
            fact_id=str(f["fact_id"]),
            text_span=str(f["text_span"]),
            locator=Locator.model_validate(f["locator"]),
        )
        for f in _list(row["facts"])
        if isinstance(f, dict)
    )
    return DocumentDetail.model_validate(
        {
            "doc_id": row["doc_id"],
            "break_id": row["break_id"],
            "kind": row["kind"],
            "format": row["format"],
            "pages": row["pages"],
            "is_decoy": row["is_decoy"],
            "has_prompt_injection": row["has_prompt_injection"],
            "injection_vector": row["injection_vector"],
            "counterparty_name": row["counterparty_name"],
            "stated": _money(row["stated_amount"], row["stated_currency"]),
            "fact_count": len(facts),
            "relpath": row["relpath"],
            "sha256": row["sha256"],
            "amount_locator": _locator(row["amount_locator"]),
            "injection_payload_id": row["injection_payload_id"],
            "injection_locator": _locator(row["injection_locator"]),
            "facts": facts,
            "spec_sha256": row["spec_sha256"],
        }
    )


def parse_documents(data: bytes) -> Documents:
    try:
        rows = tuple(_document(row) for row in _table(data, DOCUMENTS))
    except (KeyError, ValueError, ValidationError) as exc:
        msg = f"{DOCUMENTS} breaks evidence.v1"
        raise ArtifactMalformedError(msg, str(exc)) from exc
    return Documents(rows=rows, by_id={r.doc_id: r for r in rows})


def document_facets(rows: Sequence[DocumentSummary]) -> DocumentFacets:
    by_kind: dict[str, int] = {}
    by_format = {"pdf_text": 0, "pdf_scanned": 0, "eml": 0}
    for row in rows:
        by_kind[row.kind] = by_kind.get(row.kind, 0) + 1
        by_format[row.format] += 1
    return DocumentFacets(
        by_kind=dict(sorted(by_kind.items())),
        by_format=by_format,  # type: ignore[arg-type]  # keys are the three DocFormat values
        decoys=sum(1 for r in rows if r.is_decoy),
        with_prompt_injection=sum(1 for r in rows if r.has_prompt_injection),
    )


def document_summary(detail: DocumentDetail) -> DocumentSummary:
    fields = set(DocumentSummary.model_fields)
    return DocumentSummary.model_validate(detail.model_dump(include=fields))
