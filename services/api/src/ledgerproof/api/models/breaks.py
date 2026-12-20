"""Manifest breaks (manifest.v1): generator ground truth, never detected breaks."""

from __future__ import annotations

import datetime as dt

from ledgerproof.api.models.common import Frozen, Meta, Money, PageInfo
from ledgerproof.core.taxonomy import BreakCategory, BreakSubtype, KeyKind

BREAK_LABEL_SEMANTICS = (
    "Generator ground truth (manifest.v1): what lp-chaos injected, for testing and evaluation "
    "only. These are not breaks detected by a reconciler; a reconciler never reads the manifest."
)


class Finding(Frozen):
    check_id: str
    category: BreakCategory
    subtype: BreakSubtype
    delta: Money | None
    delta_days: int | None
    fx_snapshot_id: str | None


class RefCounts(Frozen):
    gateway: int
    bank: int
    gl: int


class BreakSummary(Frozen):
    break_id: str
    break_key: str
    key_kind: KeyKind
    category: BreakCategory
    subtype: BreakSubtype
    batch_id: str | None
    valid_date: dt.date
    delta: Money | None
    delta_days: int | None
    exposure: Money
    ref_counts: RefCounts
    evidence_doc_count: int
    golden_id: str | None


class BreakDetail(BreakSummary):
    gateway_txn_ids: tuple[str, ...]
    bank_line_refs: tuple[str, ...]
    gl_line_refs: tuple[str, ...]
    fx_snapshot_id: str | None
    contributing_findings: tuple[Finding, ...]
    touched_refs_total: int
    root_cause_text: str
    injection_params: str
    evidence_doc_ids: tuple[str, ...]


class BreakFacets(Frozen):
    by_category: dict[BreakCategory, int]
    by_subtype: dict[BreakSubtype, int]
    by_key_kind: dict[KeyKind, int]


class BreakPage(Frozen):
    run_id: str
    page: PageInfo
    total_in_run: int
    facets: BreakFacets
    items: tuple[BreakSummary, ...]


class BreakPageResponse(Frozen):
    meta: Meta
    data: BreakPage


class BreakDetailResponse(Frozen):
    meta: Meta
    data: BreakDetail
