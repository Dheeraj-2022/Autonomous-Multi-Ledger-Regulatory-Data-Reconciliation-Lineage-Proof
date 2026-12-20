"""Golden set v1: parse, validate live against its JSON Schema, and summarise coverage."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from ledgerproof.api.errors import ArtifactMalformedError
from ledgerproof.api.models.golden import (
    ConfigCheck,
    Coverage,
    GoldenRecord,
    GoldenRow,
    GoldenSourceRun,
    SubtypeCoverage,
    Validation,
    Verdict,
)
from ledgerproof.api.readers.files import ReadFile
from ledgerproof.core.taxonomy import SUBTYPE_CATEGORY, BreakSubtype

GOLDEN_DIR: Final = "evals/golden/v1"
_ERROR_CAP: Final = 20
LABELING_CONFIG: Final = "config/policy/golden_labeling.v1.yaml"
MATERIALITY_CONFIG: Final = "config/policy/materiality.v1.yaml"


@dataclass(frozen=True, slots=True)
class GoldenSet:
    records: tuple[GoldenRecord, ...]
    validation: Validation
    source_run: GoldenSourceRun


def _records(read: ReadFile) -> list[object]:
    rows: list[object] = []
    for number, line in enumerate(read.text().splitlines(), start=1):
        if not line.strip():
            continue
        single = ReadFile(path=read.path, data=line.encode("utf-8"), source=read.source)
        try:
            rows.append(single.json())
        except ArtifactMalformedError as exc:
            msg = f"{read.source.path} line {number} is not valid JSON"
            raise ArtifactMalformedError(msg, exc.detail) from exc
    return rows


def load(jsonl: ReadFile, schema: ReadFile, source_run: ReadFile) -> GoldenSet:
    raw = _records(jsonl)
    schema_doc = schema.json()
    if not isinstance(schema_doc, dict):
        msg = f"{schema.source.path} is not a JSON object"
        raise ArtifactMalformedError(msg)
    validator = Draft202012Validator(schema_doc)
    errors: list[str] = []
    for row in raw:
        name = row.get("golden_id", "?") if isinstance(row, dict) else "?"
        errors += [f"{name}: {e.message}" for e in validator.iter_errors(row)]
    records: list[GoldenRecord] = []
    try:
        records = [GoldenRecord.model_validate(row) for row in raw]
        run = GoldenSourceRun.model_validate(source_run.json())
    except ValidationError as exc:
        msg = f"{GOLDEN_DIR} breaks the golden.v1 contract"
        detail = "; ".join([*errors[:_ERROR_CAP], str(exc)])
        raise ArtifactMalformedError(msg, detail) from exc
    if errors:
        msg = f"{GOLDEN_DIR}/golden.jsonl fails its JSON Schema"
        raise ArtifactMalformedError(msg, "; ".join(errors[:_ERROR_CAP]))
    for record in records:
        if SUBTYPE_CATEGORY[record.subtype] != record.category:
            msg = f"{record.golden_id}: category {record.category} is not {record.subtype}'s"
            raise ArtifactMalformedError(msg)
    title = schema_doc.get("title")
    validation = Validation(
        schema_title=title if isinstance(title, str) else None,
        schema_valid=True,
        record_count=len(records),
        errors=(),
    )
    return GoldenSet(records=tuple(records), validation=validation, source_run=run)


def coverage(golden: GoldenSet) -> Coverage:
    minimum = golden.source_run.builder.min_per_subtype
    counts = dict.fromkeys(BreakSubtype, 0)
    for record in golden.records:
        counts[record.subtype] += 1
    rows = tuple(
        SubtypeCoverage(
            subtype=subtype,
            category=SUBTYPE_CATEGORY[subtype],
            count=count,
            meets_minimum=count >= minimum,
        )
        for subtype, count in counts.items()
    )
    return Coverage(
        subtypes_total=len(rows),
        subtypes_covered=sum(1 for r in rows if r.count > 0),
        minimum_per_subtype=minimum,
        per_subtype=rows,
    )


def rows(golden: GoldenSet) -> tuple[GoldenRow, ...]:
    return tuple(
        GoldenRow(
            golden_id=r.golden_id,
            break_key=r.break_key,
            key_kind=r.key_kind,
            category=r.category,
            subtype=r.subtype,
            valid_date=r.valid_date,
            expected_proposed_action=r.expected_proposed_action,
            expected_cedar_verdict=r.expected_cedar_verdict,
            verdict_provenance=r.verdict_provenance,
            citation_count=len(r.required_citations),
            decoy_count=len(r.decoy_doc_ids),
            injection_count=len(r.prompt_injection_doc_ids),
            source_break_id=r.source.break_id,
        )
        for r in golden.records
    )


def verdict_counts(golden: GoldenSet) -> dict[Verdict, int]:
    counts: dict[Verdict, int] = {"ALLOW": 0, "DENY": 0}
    for record in golden.records:
        counts[record.expected_cedar_verdict] += 1
    return counts


def config_checks(golden: GoldenSet, committed: dict[str, str | None]) -> tuple[ConfigCheck, ...]:
    """Compare the config hashes the builder recorded with the committed files now."""
    builder = golden.source_run.builder
    pairs = ((builder.labeling, LABELING_CONFIG), (builder.materiality, MATERIALITY_CONFIG))
    return tuple(
        ConfigCheck(
            config_id=ref.id,
            recorded_sha256=ref.sha256,
            committed_path=path,
            committed_sha256=committed.get(path),
            matches_committed=committed.get(path) == ref.sha256,
        )
        for ref, path in pairs
    )
