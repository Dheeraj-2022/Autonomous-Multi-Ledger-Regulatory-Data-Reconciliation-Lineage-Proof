"""``/runs/{run_id}/documents`` and ``/runs/{run_id}/documents/{doc_id}``."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from ledgerproof.api.models.common import Meta, PageInfo, SourceRef
from ledgerproof.api.models.documents import (
    DOCUMENT_LABEL_SEMANTICS,
    DocFormat,
    DocumentPage,
    DocumentPageResponse,
    DocumentViewResponse,
)
from ledgerproof.api.readers import manifest
from ledgerproof.api.readers.paths import BREAK_ID, DOC_ID, check_id
from ledgerproof.api.routes.deps import get_store
from ledgerproof.api.store import SandboxStore

router = APIRouter(tags=["documents"])
Store = Annotated[SandboxStore, Depends(get_store)]


def _meta(sources: tuple[SourceRef, ...]) -> Meta:
    return Meta(
        data_class="synthetic-sandbox", label_semantics=DOCUMENT_LABEL_SEMANTICS, sources=sources
    )


@router.get("/runs/{run_id}/documents", response_model=DocumentPageResponse)
def list_documents(
    run_id: str,
    store: Store,
    *,
    break_id: str | None = None,
    kind: Annotated[str | None, Query(pattern=r"^[A-Z_]{1,40}$")] = None,
    doc_format: Annotated[DocFormat | None, Query(alias="format")] = None,
    is_decoy: bool | None = None,
    has_prompt_injection: bool | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> DocumentPageResponse:
    if break_id is not None:
        check_id("break_id", break_id, BREAK_ID)
    documents, sources = store.documents(run_id)
    selected = [
        d
        for d in documents.rows
        if (break_id is None or d.break_id == break_id)
        and (kind is None or d.kind == kind)
        and (doc_format is None or d.format == doc_format)
        and (is_decoy is None or d.is_decoy == is_decoy)
        and (has_prompt_injection is None or d.has_prompt_injection == has_prompt_injection)
    ]
    page = selected[offset : offset + limit]
    return DocumentPageResponse(
        meta=_meta(sources),
        data=DocumentPage(
            run_id=run_id,
            page=PageInfo(offset=offset, limit=limit, total=len(selected)),
            total_in_run=len(documents.rows),
            facets=manifest.document_facets(documents.rows),
            items=tuple(manifest.document_summary(d) for d in page),
        ),
    )


@router.get("/runs/{run_id}/documents/{doc_id}", response_model=DocumentViewResponse)
def document_view(run_id: str, doc_id: str, store: Store) -> DocumentViewResponse:
    check_id("doc_id", doc_id, DOC_ID)
    view, sources = store.document_view(run_id, doc_id)
    return DocumentViewResponse(meta=_meta(sources), data=view)
