"""``/health`` and ``/capabilities``. Both are static: no I/O, no clock."""

from __future__ import annotations

from typing import Final

from fastapi import APIRouter

from ledgerproof.api.models.common import Meta
from ledgerproof.api.models.meta import (
    Capabilities,
    CapabilitiesResponse,
    Capability,
    Health,
    HealthResponse,
)

router = APIRouter(tags=["service"])

_DISCLOSURE_META: Final = Meta(
    data_class="service-disclosure",
    label_semantics="Static disclosure written in code (ADR-0006), not read from an artifact.",
)

_AVAILABLE: Final = (
    Capability(
        id="status",
        name="L00 status and gate evidence",
        available=True,
        description=(
            "docs/STATUS.md parsed into gate steps; the local gate log reported separately."
        ),
    ),
    Capability(
        id="runs",
        name="Synthetic dataset runs",
        available=True,
        description="run.json, manifest summary, ledger samples and on-demand file integrity.",
    ),
    Capability(
        id="breaks",
        name="Labelled break ground truth",
        available=True,
        description="Generator manifest labels for testing and evaluation; not detected breaks.",
    ),
    Capability(
        id="evidence",
        name="Synthetic evidence documents",
        available=True,
        description="Metadata and inert text previews of text PDFs and e-mails.",
    ),
    Capability(
        id="golden",
        name="Golden set v1",
        available=True,
        description="100 labelled breaks with provisional-L00 verdict labels.",
    ),
)

_UNAVAILABLE: Final = (
    Capability(
        id="ingestion",
        name="Ingestion and bi-temporal canonical store",
        available=False,
        description=(
            "Phase 1 only: a ledger close from the PostgreSQL connector is captured, proved"
            " complete and sealed in a signed manifest that lpi-verify checks offline."
            " Nothing is published and no as-of reads exist; this API reads none of it."
        ),
        owning_layer="L01",
    ),
    Capability(
        id="reconciliation",
        name="Production reconciliation / matching API",
        available=False,
        description="Not built. Breaks shown are generator labels, not matcher output.",
        owning_layer="L03",
    ),
    Capability(
        id="investigation",
        name="Investigation agents",
        available=False,
        description="Not built. No LLM is called anywhere.",
        owning_layer="later layer",
    ),
    Capability(
        id="policy",
        name="Cedar policy decisions",
        available=False,
        description="Not built. Golden verdicts are provisional labels, not Cedar decisions.",
        owning_layer="later layer",
    ),
    Capability(
        id="approvals",
        name="Human approvals",
        available=False,
        description="Not built.",
        owning_layer="later layer",
    ),
    Capability(
        id="write_back",
        name="Ledger write-back",
        available=False,
        description="Not built. This API is read-only.",
        owning_layer="later layer",
    ),
    Capability(
        id="audit_chain",
        name="Per-tenant audit hash chain",
        available=False,
        description="Not built. Hashes shown are file content hashes, not an audit chain.",
        owning_layer="L01",
    ),
    Capability(
        id="run_generation",
        name="Starting dataset generation",
        available=False,
        description="The API never runs commands. Generate with lp-chaos on the command line.",
    ),
)


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        meta=_DISCLOSURE_META,
        data=Health(status="ok", service="ledgerproof-api", api_version="v1", layer="L00"),
    )


@router.get("/capabilities", response_model=CapabilitiesResponse)
def capabilities() -> CapabilitiesResponse:
    return CapabilitiesResponse(
        meta=_DISCLOSURE_META,
        data=Capabilities(
            read_only=True,
            disclosure=(
                "Ledgerproof is at L00 (foundation and golden sandbox). This API reads L00 "
                "artifacts only. Every capability listed as unavailable is not built."
            ),
            available=_AVAILABLE,
            unavailable=_UNAVAILABLE,
        ),
    )
