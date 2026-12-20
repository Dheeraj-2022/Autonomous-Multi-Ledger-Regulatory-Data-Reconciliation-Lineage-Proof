"""Dataset runs (run.v1), manifest summary, samples and file integrity."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ledgerproof.api.models.common import DecimalString, Frozen, Meta, Sha256Hex
from ledgerproof.api.models.status import GateStep


class ConfigRef(Frozen):
    id: str
    version: int
    sha256: Sha256Hex


class GeneratorRef(Frozen):
    package: str
    version: str


class RunConfigs(Frozen):
    generator: ConfigRef
    tolerances: ConfigRef


class RunIdentity(Frozen):
    """run.v1 without its ``files`` map: what makes a dataset reproducible."""

    schema_version: Literal["run.v1"]
    generator: GeneratorRef
    seed: int
    rows: int
    evidence: bool
    configs: RunConfigs
    dataset_sha256: Sha256Hex
    evidence_sha256: Sha256Hex
    output_sha256: Sha256Hex


class RunRecord(RunIdentity):
    """run.v1 exactly (docs/contracts/run.v1.md)."""

    files: dict[str, Sha256Hex]


class ManifestSummary(Frozen):
    """manifest/summary.json (manifest.v1 section 2). Rates are decimal strings."""

    break_events: int
    gateway_rows: int
    event_rate: DecimalString
    gateway_rows_touched: int
    rows_touched_rate: DecimalString
    batches_total: int
    batches_broken: int
    broken_batch_fraction: DecimalString
    per_subtype: dict[str, int]


RunState = Literal["complete", "incomplete", "malformed"]


class RunListItem(Frozen):
    run_id: str
    state: RunState
    problem: str | None = Field(description="Why the run is incomplete or malformed.")
    identity: RunIdentity | None
    is_golden_source: bool = Field(
        description="dataset_sha256 equals evals/golden/v1/source_run.json's."
    )


class RunList(Frozen):
    chaos_root: str
    chaos_root_present: bool
    runs: tuple[RunListItem, ...]
    golden_source_dataset_sha256: Sha256Hex
    create_command: str = Field(description="The CLI command that creates the L00 dataset.")


class RunListResponse(Frozen):
    meta: Meta
    data: RunList


class EffectiveConfig(Frozen):
    role: Literal["generator", "tolerances"]
    path: str
    sha256: Sha256Hex
    recorded_sha256: Sha256Hex
    matches_run_record: bool
    committed_path: str
    committed_sha256: Sha256Hex | None
    same_as_committed: bool
    text: str


class VerifierQuote(Frozen):
    """lp-verify's result as docs/STATUS.md records it. The API never runs lp-verify."""

    source: Literal["docs/STATUS.md"]
    evidence_context: str | None = Field(description="Where and when, from the STATUS heading.")
    step: GateStep
    note: str


class RunDetail(Frozen):
    run_id: str
    dataset_dir: str
    record: RunIdentity
    summary: ManifestSummary
    file_counts: dict[str, int]
    files_total: int
    effective_configs: tuple[EffectiveConfig, ...]
    is_golden_source: bool
    golden_source_dataset_sha256: Sha256Hex
    verifier: VerifierQuote | None = Field(
        description="Present only when STATUS.md's verify proof names this dataset directory."
    )
    verification_note: str


class RunDetailResponse(Frozen):
    meta: Meta
    data: RunDetail


class FileSample(Frozen):
    file: str
    files_in_family: int
    lines: tuple[str, ...] = Field(description="Raw lines, untrusted text.")
    total_lines: int


class RunSamples(Frozen):
    run_id: str
    ledgers: dict[str, FileSample]
    reference: dict[str, FileSample]
    untrusted: Literal[True]


class RunSamplesResponse(Frozen):
    meta: Meta
    data: RunSamples


class HashComparison(Frozen):
    name: Literal["dataset_sha256", "evidence_sha256", "output_sha256"]
    stored: Sha256Hex
    computed: Sha256Hex
    matches: bool


class FileIssue(Frozen):
    path: str
    stored: Sha256Hex | None
    computed: Sha256Hex | None


class RunIntegrity(Frozen):
    run_id: str
    scope: str = Field(description="What this check proves, and what it does not.")
    files_recorded: int
    files_present: int
    files_matching: int
    missing_total: int
    extra_total: int
    mismatched_total: int
    links_total: int
    missing: tuple[FileIssue, ...]
    extra: tuple[FileIssue, ...]
    mismatched: tuple[FileIssue, ...]
    links: tuple[str, ...]
    list_cap: int
    tree_hashes: tuple[HashComparison, ...]
    intact: bool = Field(description="Every recorded file present and matching, no extras.")
    elapsed_ms: int


class RunIntegrityResponse(Frozen):
    meta: Meta
    data: RunIntegrity
