"""``/runs/{run_id}/breaks`` and ``/runs/{run_id}/breaks/{break_id}``."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from ledgerproof.api.errors import NotFoundError
from ledgerproof.api.models.breaks import (
    BREAK_LABEL_SEMANTICS,
    BreakDetailResponse,
    BreakPage,
    BreakPageResponse,
)
from ledgerproof.api.models.common import Meta, PageInfo, SourceRef
from ledgerproof.api.readers import manifest
from ledgerproof.api.readers.paths import BREAK_ID, check_id
from ledgerproof.api.routes.deps import get_store
from ledgerproof.api.store import SandboxStore
from ledgerproof.core.taxonomy import BreakCategory, BreakSubtype, KeyKind

router = APIRouter(tags=["breaks"])
Store = Annotated[SandboxStore, Depends(get_store)]


def _meta(sources: tuple[SourceRef, ...]) -> Meta:
    return Meta(
        data_class="synthetic-sandbox", label_semantics=BREAK_LABEL_SEMANTICS, sources=sources
    )


@router.get("/runs/{run_id}/breaks", response_model=BreakPageResponse)
def list_breaks(
    run_id: str,
    store: Store,
    *,
    category: BreakCategory | None = None,
    subtype: BreakSubtype | None = None,
    key_kind: KeyKind | None = None,
    in_golden: bool | None = None,
    q: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> BreakPageResponse:
    breaks, sources = store.breaks(run_id)
    selected = [
        b
        for b in breaks.rows
        if (category is None or b.category == category)
        and (subtype is None or b.subtype == subtype)
        and (key_kind is None or b.key_kind == key_kind)
        and (in_golden is None or (b.golden_id is not None) == in_golden)
        and (q is None or manifest.break_matches(b, q))
    ]
    page = selected[offset : offset + limit]
    return BreakPageResponse(
        meta=_meta(sources),
        data=BreakPage(
            run_id=run_id,
            page=PageInfo(offset=offset, limit=limit, total=len(selected)),
            total_in_run=len(breaks.rows),
            facets=manifest.break_facets(breaks.rows),
            items=tuple(manifest.summary(b) for b in page),
        ),
    )


@router.get("/runs/{run_id}/breaks/{break_id}", response_model=BreakDetailResponse)
def break_detail(run_id: str, break_id: str, store: Store) -> BreakDetailResponse:
    check_id("break_id", break_id, BREAK_ID)
    breaks, sources = store.breaks(run_id)
    found = breaks.by_id.get(break_id)
    if found is None:
        msg = f"{break_id} is not in {run_id}'s manifest"
        raise NotFoundError(msg)
    return BreakDetailResponse(meta=_meta(sources), data=found)
