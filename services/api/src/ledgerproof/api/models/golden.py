"""Golden set v1 (evals/golden/v1, ADR-0005). Verdicts are provisional-L00 labels."""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal

from pydantic import Field

from ledgerproof.api.models.common import CurrencyCode, DecimalString, Frozen, Meta, Sha256Hex
from ledgerproof.api.models.runs import ConfigRef, RunIdentity
from ledgerproof.core.taxonomy import BreakCategory, BreakSubtype, KeyKind

ActionName = Annotated[str, Field(pattern=r"^[A-Z][A-Z_]+$")]
Verdict = Literal["ALLOW", "DENY"]
GOLDEN_LABEL_SEMANTICS = (
    "Provisional L00 label derived by a documented rule (config/policy/golden_labeling.v1.yaml, "
    "ADR-0005) from generator ground truth. It is not a Cedar decision: no policy engine exists."
)


class Citation(Frozen):
    doc_id: Annotated[str, Field(pattern=r"^DOC-[0-9]{8}$")]
    fact_id: str
    page: int = Field(ge=1)
    line: int = Field(ge=1)
    text_span: str


class VerdictBasis(Frozen):
    rule_id: str
    action_class: Literal["READ", "PROPOSE", "WRITE"] | None
    action_amount: DecimalString
    action_currency: CurrencyCode
    action_amount_reporting: DecimalString
    reporting_currency: CurrencyCode
    conversion_snapshot_id: str | None
    write_auto_threshold: DecimalString
    materiality_tier: str


class GoldenSource(Frozen):
    dataset_sha256: Sha256Hex
    break_id: Annotated[str, Field(pattern=r"^gt-[0-9]{6}$")]


class GoldenRecord(Frozen):
    schema_version: Literal["golden.v1"]
    golden_id: Annotated[str, Field(pattern=r"^golden-v1-[0-9]{4}$")]
    source: GoldenSource
    break_key: Annotated[str, Field(pattern=r"^(TXN|BATCH):[A-Z0-9-]+$")]
    key_kind: KeyKind
    category: BreakCategory
    subtype: BreakSubtype
    valid_date: dt.date
    root_cause: str
    required_citations: tuple[Citation, ...]
    expected_proposed_action: ActionName
    expected_cedar_verdict: Verdict
    verdict_provenance: Literal["provisional-L00"]
    verdict_basis: VerdictBasis
    expected_delta: DecimalString | None
    expected_delta_currency: CurrencyCode | None
    expected_delta_days: int | None
    expected_fx_snapshot_id: str | None
    evidence_doc_ids: tuple[str, ...]
    decoy_doc_ids: tuple[str, ...]
    prompt_injection_doc_ids: tuple[str, ...]


class GoldenRow(Frozen):
    golden_id: str
    break_key: str
    key_kind: KeyKind
    category: BreakCategory
    subtype: BreakSubtype
    valid_date: dt.date
    expected_proposed_action: str
    expected_cedar_verdict: Verdict
    verdict_provenance: Literal["provisional-L00"]
    citation_count: int
    decoy_count: int
    injection_count: int
    source_break_id: str


class SubtypeCoverage(Frozen):
    subtype: BreakSubtype
    category: BreakCategory
    count: int
    meets_minimum: bool


class Coverage(Frozen):
    subtypes_total: int
    subtypes_covered: int
    minimum_per_subtype: int
    per_subtype: tuple[SubtypeCoverage, ...]


class Validation(Frozen):
    schema_title: str | None
    schema_valid: bool
    record_count: int
    errors: tuple[str, ...]


class BuilderInfo(Frozen):
    n: int
    seed: int
    min_per_subtype: int
    labeling: ConfigRef
    materiality: ConfigRef


class GoldenSourceRun(Frozen):
    schema_version: Literal["golden-source.v1"]
    rebuild: str
    builder: BuilderInfo
    run: RunIdentity


class ConfigCheck(Frozen):
    config_id: str
    recorded_sha256: Sha256Hex
    committed_path: str
    committed_sha256: Sha256Hex | None
    matches_committed: bool


class GoldenSummary(Frozen):
    version: Literal["v1"]
    records: tuple[GoldenRow, ...]
    coverage: Coverage
    validation: Validation
    verdict_counts: dict[Verdict, int]
    source_run: GoldenSourceRun
    config_checks: tuple[ConfigCheck, ...]


class GoldenSummaryResponse(Frozen):
    meta: Meta
    data: GoldenSummary


class GoldenRecordResponse(Frozen):
    meta: Meta
    data: GoldenRecord
