"""Run records (run.v1), manifest summary, effective configs and raw samples."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from pydantic import ValidationError

from ledgerproof.api.errors import ArtifactMalformedError, IntegrityMismatchError
from ledgerproof.api.models.runs import (
    FileSample,
    ManifestSummary,
    RunRecord,
    VerifierQuote,
)
from ledgerproof.api.models.status import StatusReport
from ledgerproof.api.readers.files import ReadFile

CREATE_COMMAND: Final = "uv run lp-chaos generate --seed 42 --rows 100000 --force"
VERIFY_STEP: Final = 4
VERIFIER_NOTE: Final = (
    "Quoted from docs/STATUS.md. It applies to this directory as it was when STATUS.md was "
    "written; this API does not run lp-verify, so the current files are not re-verified."
)
VERIFICATION_NOTE: Final = (
    "This API does not run lp-verify and does not prove reconciliation correctness. "
    "Use the integrity check for file hashes; oracle verification is quoted from "
    "docs/STATUS.md when it names this dataset directory."
)
LEDGER_FAMILIES: Final[tuple[tuple[str, str, str], ...]] = (
    ("gateway", "ledgers/gateway/", ".csv"),
    ("bank_a_mt940", "ledgers/bank/bank_a_", ".mt940"),
    ("bank_b_csv", "ledgers/bank/bank_b_", ".csv"),
    ("erp_gl", "ledgers/erp/", ".csv"),
)
REFERENCE_FILES: Final = (
    "merchants",
    "bank_accounts",
    "chart_of_accounts",
    "rate_cards",
    "fx_snapshots",
    "business_calendar",
)
EFFECTIVE_CONFIGS: Final = (
    ("generator", "run/generator.config.yaml", "config/generator/default.v1.yaml"),
    ("tolerances", "run/tolerances.config.yaml", "config/recon/tolerances.v1.yaml"),
)


def parse_record(read: ReadFile) -> RunRecord:
    try:
        return RunRecord.model_validate(read.json())
    except ValidationError as exc:
        msg = f"{read.source.path} breaks run.v1"
        raise ArtifactMalformedError(msg, str(exc)) from exc


def check_recorded(read: ReadFile, rel: str, record: RunRecord) -> ReadFile:
    """Refuse a file whose bytes differ from the sha256 its run.json records."""
    stored = record.files.get(rel)
    if stored is None:
        msg = f"{rel} is not listed in run.json"
        raise ArtifactMalformedError(msg)
    if stored != read.source.sha256:
        msg = f"{rel} does not match the sha256 recorded in run.json"
        raise IntegrityMismatchError(msg, f"stored {stored}, computed {read.source.sha256}")
    return read


def parse_summary(read: ReadFile) -> ManifestSummary:
    try:
        return ManifestSummary.model_validate(read.json())
    except ValidationError as exc:
        msg = f"{read.source.path} breaks manifest.v1 section 2"
        raise ArtifactMalformedError(msg, str(exc)) from exc


def file_counts(record: RunRecord) -> dict[str, int]:
    counts: dict[str, int] = {}
    for rel in record.files:
        top = rel.split("/", 1)[0]
        counts[top] = counts.get(top, 0) + 1
    return dict(sorted(counts.items()))


def verifier_quote(run_id: str, status: StatusReport) -> VerifierQuote | None:
    """STATUS.md's verify step, only if its proof names ``out/chaos/<run_id>``."""
    for step in status.steps:
        if step.index == VERIFY_STEP and f"out/chaos/{run_id}" in step.proof:
            return VerifierQuote(
                source="docs/STATUS.md",
                evidence_context=status.evidence_context,
                step=step,
                note=VERIFIER_NOTE,
            )
    return None


def family_files(record: RunRecord, prefix: str, suffix: str) -> list[str]:
    return sorted(rel for rel in record.files if rel.startswith(prefix) and rel.endswith(suffix))


def sample(read: ReadFile, rel: str, family_size: int, lines: int) -> FileSample:
    all_lines = read.text().splitlines()
    return FileSample(
        file=rel,
        files_in_family=family_size,
        lines=tuple(all_lines[:lines]),
        total_lines=len(all_lines),
    )


def _first_with_data(family: list[str], load: Callable[[str], ReadFile], lines: int) -> FileSample:
    """The first file of the family with more than a header line (some days have no rows)."""
    chosen = sample(load(family[0]), family[0], len(family), lines)
    for rel in family[1:]:
        if chosen.total_lines > 1:
            break
        chosen = sample(load(rel), rel, len(family), lines)
    return chosen


def samples(
    record: RunRecord, load: Callable[[str], ReadFile], lines: int
) -> tuple[dict[str, FileSample], dict[str, FileSample]]:
    ledgers: dict[str, FileSample] = {}
    for name, prefix, suffix in LEDGER_FAMILIES:
        family = family_files(record, prefix, suffix)
        if not family:
            msg = f"run.json lists no {prefix}*{suffix} files"
            raise ArtifactMalformedError(msg)
        ledgers[name] = _first_with_data(family, load, lines)
    reference: dict[str, FileSample] = {}
    for name in REFERENCE_FILES:
        rel = f"reference/{name}.csv"
        reference[name] = sample(load(rel), rel, 1, lines)
    return ledgers, reference
