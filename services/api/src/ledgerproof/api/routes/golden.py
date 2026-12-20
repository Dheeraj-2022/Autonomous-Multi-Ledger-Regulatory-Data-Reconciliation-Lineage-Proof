"""``/golden`` and ``/golden/{golden_id}``."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from ledgerproof.api.errors import NotFoundError
from ledgerproof.api.models.common import Meta, SourceRef
from ledgerproof.api.models.golden import (
    GOLDEN_LABEL_SEMANTICS,
    GoldenRecordResponse,
    GoldenSummary,
    GoldenSummaryResponse,
)
from ledgerproof.api.readers import golden
from ledgerproof.api.readers.paths import GOLDEN_ID, check_id
from ledgerproof.api.routes.deps import get_store
from ledgerproof.api.store import SandboxStore

router = APIRouter(tags=["golden"])
Store = Annotated[SandboxStore, Depends(get_store)]


def _meta(sources: tuple[SourceRef, ...]) -> Meta:
    return Meta(
        data_class="synthetic-sandbox",
        label_semantics=GOLDEN_LABEL_SEMANTICS,
        sources=sources,
    )


@router.get("/golden", response_model=GoldenSummaryResponse)
def golden_summary(store: Store) -> GoldenSummaryResponse:
    loaded, sources = store.golden()
    committed = {
        path: store.committed_sha256(path)
        for path in (golden.LABELING_CONFIG, golden.MATERIALITY_CONFIG)
    }
    return GoldenSummaryResponse(
        meta=_meta(sources),
        data=GoldenSummary(
            version="v1",
            records=golden.rows(loaded),
            coverage=golden.coverage(loaded),
            validation=loaded.validation,
            verdict_counts=golden.verdict_counts(loaded),
            source_run=loaded.source_run,
            config_checks=golden.config_checks(loaded, committed),
        ),
    )


@router.get("/golden/{golden_id}", response_model=GoldenRecordResponse)
def golden_record(golden_id: str, store: Store) -> GoldenRecordResponse:
    check_id("golden_id", golden_id, GOLDEN_ID)
    loaded, sources = store.golden()
    for record in loaded.records:
        if record.golden_id == golden_id:
            return GoldenRecordResponse(meta=_meta(sources), data=record)
    msg = f"{golden_id} is not in golden set v1"
    raise NotFoundError(msg)
