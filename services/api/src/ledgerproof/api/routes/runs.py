"""``/runs``, ``/runs/{run_id}``, ``/runs/{run_id}/samples`` and ``/runs/{run_id}/integrity``."""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query

from ledgerproof.api.models.common import Meta, SourceRef
from ledgerproof.api.models.runs import (
    EffectiveConfig,
    RunDetail,
    RunDetailResponse,
    RunIdentity,
    RunIntegrityResponse,
    RunList,
    RunListResponse,
    RunSamples,
    RunSamplesResponse,
)
from ledgerproof.api.readers import integrity, runs
from ledgerproof.api.readers.files import ReadFile
from ledgerproof.api.readers.paths import repo_relpath
from ledgerproof.api.routes.deps import get_store
from ledgerproof.api.store import SandboxStore

router = APIRouter(tags=["runs"])
Store = Annotated[SandboxStore, Depends(get_store)]
SYNTHETIC: Final = (
    "Deterministic synthetic sandbox data from lp-chaos. Not a production ledger and not a "
    "live reconciliation."
)
INTEGRITY_CAP: Final = 50


def _meta(sources: tuple[SourceRef, ...], semantics: str = SYNTHETIC) -> Meta:
    return Meta(data_class="synthetic-sandbox", label_semantics=semantics, sources=sources)


@router.get("/runs", response_model=RunListResponse)
def list_runs(store: Store) -> RunListResponse:
    present, items, sources = store.list_runs()
    golden_sha = store.golden_source_dataset_sha256()
    return RunListResponse(
        meta=_meta(sources),
        data=RunList(
            chaos_root="out/chaos",
            chaos_root_present=present,
            runs=items,
            golden_source_dataset_sha256=golden_sha,
            create_command=runs.CREATE_COMMAND,
        ),
    )


@router.get("/runs/{run_id}", response_model=RunDetailResponse)
def run_detail(run_id: str, store: Store) -> RunDetailResponse:
    record, record_file = store.run_record(run_id)
    summary_file = store.run_file(run_id, record, "manifest/summary.json")
    sources = [record_file.source, summary_file.source]
    configs: list[EffectiveConfig] = []
    for role, rel, committed_rel in runs.EFFECTIVE_CONFIGS:
        read = store.run_file(run_id, record, rel)
        sources.append(read.source)
        recorded = getattr(record.configs, role).sha256
        committed = store.committed_sha256(committed_rel)
        configs.append(
            EffectiveConfig(
                role=role,  # type: ignore[arg-type]  # EFFECTIVE_CONFIGS holds the two roles
                path=rel,
                sha256=read.source.sha256,
                recorded_sha256=recorded,
                matches_run_record=read.source.sha256 == recorded,
                committed_path=committed_rel,
                committed_sha256=committed,
                same_as_committed=committed == read.source.sha256,
                text=read.text(),
            )
        )
    status, status_source = store.status()
    golden_sha = store.golden_source_dataset_sha256()
    quote = runs.verifier_quote(run_id, status)
    if quote is not None:
        sources.append(status_source)
    return RunDetailResponse(
        meta=_meta(tuple(sources)),
        data=RunDetail(
            run_id=run_id,
            dataset_dir=repo_relpath(store.repo, store.run_dir(run_id)),
            record=RunIdentity.model_validate(record.model_dump(exclude={"files"})),
            summary=runs.parse_summary(summary_file),
            file_counts=runs.file_counts(record),
            files_total=len(record.files),
            effective_configs=tuple(configs),
            is_golden_source=record.dataset_sha256 == golden_sha,
            golden_source_dataset_sha256=golden_sha,
            verifier=quote,
            verification_note=runs.VERIFICATION_NOTE,
        ),
    )


@router.get("/runs/{run_id}/samples", response_model=RunSamplesResponse)
def run_samples(
    run_id: str, store: Store, lines: Annotated[int, Query(ge=1, le=50)] = 12
) -> RunSamplesResponse:
    record, record_file = store.run_record(run_id)
    sources = [record_file.source]

    def load(rel: str) -> ReadFile:
        read = store.run_file(run_id, record, rel)
        sources.append(read.source)
        return read

    ledgers, reference = runs.samples(record, load, lines)
    return RunSamplesResponse(
        meta=_meta(tuple(sources), SYNTHETIC + " Lines are raw, untrusted text."),
        data=RunSamples(run_id=run_id, ledgers=ledgers, reference=reference, untrusted=True),
    )


@router.get("/runs/{run_id}/integrity", response_model=RunIntegrityResponse)
def run_integrity(run_id: str, store: Store) -> RunIntegrityResponse:
    record, record_file = store.run_record(run_id)
    report = integrity.check(run_id, store.run_dir(run_id), record, INTEGRITY_CAP)
    return RunIntegrityResponse(
        meta=_meta((record_file.source,), integrity.SCOPE),
        data=report,
    )
