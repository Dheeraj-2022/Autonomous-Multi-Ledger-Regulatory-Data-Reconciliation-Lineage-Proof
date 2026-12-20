"""``/status``, ``/gate/local-log`` and ``/configs``."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from ledgerproof.api.models.common import Meta
from ledgerproof.api.models.status import (
    Configs,
    ConfigsResponse,
    LocalGateLogResponse,
    StatusResponse,
)
from ledgerproof.api.routes.deps import get_store
from ledgerproof.api.store import SandboxStore

router = APIRouter(tags=["status"])
Store = Annotated[SandboxStore, Depends(get_store)]


@router.get("/status", response_model=StatusResponse)
def status(store: Store) -> StatusResponse:
    report, source = store.status()
    return StatusResponse(
        meta=Meta(
            data_class="repository-document",
            label_semantics="Parsed from docs/STATUS.md, the authority on L00 gate state.",
            sources=(source,),
        ),
        data=report,
    )


@router.get("/gate/local-log", response_model=LocalGateLogResponse)
def local_gate_log(store: Store) -> LocalGateLogResponse:
    log, sources = store.local_gate_log()
    return LocalGateLogResponse(
        meta=Meta(
            data_class="repository-document",
            label_semantics="Local, unreviewed gate run artifacts; STATUS.md is authoritative.",
            sources=sources,
        ),
        data=log,
    )


@router.get("/configs", response_model=ConfigsResponse)
def configs(store: Store) -> ConfigsResponse:
    files, sources = store.configs()
    return ConfigsResponse(
        meta=Meta(data_class="repository-document", sources=sources),
        data=Configs(files=files),
    )
