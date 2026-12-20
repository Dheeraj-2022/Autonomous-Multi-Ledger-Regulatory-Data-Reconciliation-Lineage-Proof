"""Builds golden set v1 from one generated dataset (plan Task 15, ADR-0005).

Inputs are the generator's ground truth (``manifest/breaks.parquet``,
``manifest/documents.parquet``), its ``run.json`` and the dataset's own
``reference/fx_snapshots.csv``. The evidence files themselves are not read: citations come
from the documents manifest, which is a pure function of ``(seed, rows, config)`` on every
platform, so a rebuild is byte-identical anywhere.

Selection is stratified: ``n // 12`` breaks per sub-type, each drawn from its own
``derive_rng(seed, "golden", subtype)`` stream, then the remainder from
``derive_rng(seed, "golden")`` over all breaks not yet chosen. Records are ordered by
``break_key`` and numbered ``golden-v1-0001`` onwards.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Final

from ledgerproof.core.canonical import CanonicalValue, canonical_bytes
from ledgerproof.core.taxonomy import BreakSubtype
from ledgerproof.testing.chaos_generator.cli import default_out
from ledgerproof.testing.chaos_generator.config import config_fingerprint
from ledgerproof.testing.chaos_generator.evidence.manifest import read_documents_parquet
from ledgerproof.testing.chaos_generator.evidence.spec import DocumentRecord
from ledgerproof.testing.chaos_generator.inject.manifest import read_breaks_parquet
from ledgerproof.testing.chaos_generator.inject.record import BreakRecord
from ledgerproof.testing.chaos_generator.rng import derive_rng
from ledgerproof.testing.chaos_generator.run_record import RUN_JSON
from ledgerproof.testing.golden.labeling import (
    DEFAULT_LABELING,
    DEFAULT_MATERIALITY,
    FxSnapshots,
    decide,
    load_labeling,
    load_materiality,
    money_text,
    to_reporting,
)
from ledgerproof.testing.golden.models import (
    PROVENANCE,
    SCHEMA_VERSION,
    Citation,
    GoldenLabelingConfig,
    GoldenRecordV1,
    MaterialityConfig,
    SourceRef,
    Verdict,
    VerdictBasis,
)

SUBTYPES: Final = tuple(BreakSubtype)
SOURCE_SCHEMA_VERSION: Final = "golden-source.v1"
#: run.json keys copied into source_run.json: the dataset's identity, not its file list.
_RUN_IDENTITY: Final = (
    "schema_version",
    "generator",
    "seed",
    "rows",
    "evidence",
    "configs",
    "dataset_sha256",
    "evidence_sha256",
    "output_sha256",
)


class GoldenBuildError(ValueError):
    """The dataset cannot yield the requested golden set."""


@dataclass(frozen=True, slots=True)
class GoldenSet:
    records: tuple[GoldenRecordV1, ...]
    source_run: Mapping[str, CanonicalValue]


@dataclass(frozen=True, slots=True)
class RunIdentity:
    seed: int
    rows: int
    dataset_sha256: str
    record: Mapping[str, CanonicalValue]


def _read_run(dataset: Path) -> RunIdentity:
    path = dataset / RUN_JSON
    try:
        run: object = json.loads(path.read_bytes(), parse_float=Decimal)
    except (OSError, ValueError) as exc:
        msg = f"cannot read {path}: {exc}"
        raise GoldenBuildError(msg) from exc
    if not isinstance(run, dict) or run.get("schema_version") != "run.v1":
        msg = f"{path} is not a run.v1 record"
        raise GoldenBuildError(msg)
    if run.get("evidence") is not True:
        msg = f"{dataset} has no evidence documents: generate it with --evidence all"
        raise GoldenBuildError(msg)
    seed, rows, digest = run.get("seed"), run.get("rows"), run.get("dataset_sha256")
    if not (isinstance(seed, int) and isinstance(rows, int) and isinstance(digest, str)):
        msg = f"{path} lacks seed, rows or dataset_sha256"
        raise GoldenBuildError(msg)
    return RunIdentity(seed, rows, digest, run)


def select(
    breaks: Sequence[BreakRecord], *, n: int, min_per_subtype: int, seed: int
) -> list[BreakRecord]:
    """``n`` breaks: ``n // 12`` per sub-type, then the rest from all breaks not chosen."""
    per = n // len(SUBTYPES)
    if per < min_per_subtype:
        msg = f"n={n} gives {per} per sub-type, fewer than min_per_subtype={min_per_subtype}"
        raise GoldenBuildError(msg)
    pools: dict[BreakSubtype, list[BreakRecord]] = defaultdict(list)
    for record in sorted(breaks, key=lambda record: record.break_key):
        pools[record.subtype].append(record)
    chosen: list[BreakRecord] = []
    for subtype in SUBTYPES:
        pool = pools[subtype]
        if len(pool) < per:
            msg = f"{subtype}: {len(pool)} breaks in the dataset, {per} needed"
            raise GoldenBuildError(msg)
        chosen += derive_rng(seed, "golden", subtype.value).sample(pool, per)
    taken = {record.break_key for record in chosen}
    rest = [r for s in SUBTYPES for r in pools[s] if r.break_key not in taken]
    rest.sort(key=lambda record: record.break_key)
    extra = n - len(chosen)
    if len(rest) < extra:
        msg = f"the dataset has {len(chosen) + len(rest)} breaks, {n} needed"
        raise GoldenBuildError(msg)
    chosen += derive_rng(seed, "golden").sample(rest, extra)
    return sorted(chosen, key=lambda record: record.break_key)


@dataclass(frozen=True, slots=True)
class _Context:
    dataset_sha256: str
    fx: FxSnapshots
    labeling: GoldenLabelingConfig
    materiality: MaterialityConfig


def _citations(documents: Sequence[DocumentRecord]) -> tuple[Citation, ...]:
    return tuple(
        Citation(
            doc_id=document.doc_id,
            fact_id=fact.fact_id,
            page=fact.locator.page,
            line=fact.locator.line,
            text_span=fact.text_span,
        )
        for document in sorted(documents, key=lambda document: document.doc_id)
        if not document.is_decoy
        for fact in document.facts
    )


def _basis(record: BreakRecord, ctx: _Context) -> tuple[VerdictBasis, Verdict]:
    """The verdict basis and the verdict (A7, C-8)."""
    action = ctx.labeling.subtype_actions[record.subtype]
    if action in ctx.labeling.exposure_based_actions or record.delta_amount is None:
        amount, currency = record.exposure_amount.copy_abs(), record.exposure_currency
    else:
        amount, currency = record.delta_amount.copy_abs(), record.delta_currency or ""
    reporting_currency = ctx.materiality.reporting_currency
    reporting = to_reporting(amount, currency, record.valid_date, ctx.fx, reporting_currency)
    decision = decide(action, record.category, reporting.amount, ctx.labeling, ctx.materiality)
    basis = VerdictBasis(
        rule_id=decision.rule_id,
        action_class=decision.action_class,
        action_amount=money_text(amount, currency),
        action_currency=currency,
        action_amount_reporting=money_text(reporting.amount, reporting_currency),
        reporting_currency=reporting_currency,
        conversion_snapshot_id=reporting.snapshot_id,
        write_auto_threshold=money_text(ctx.materiality.write_auto_threshold, reporting_currency),
        materiality_tier=ctx.materiality.tier_of(reporting.amount),
    )
    return basis, decision.verdict


def golden_record(
    number: int, record: BreakRecord, documents: Sequence[DocumentRecord], ctx: _Context
) -> GoldenRecordV1:
    basis, verdict = _basis(record, ctx)
    delta = record.delta_amount
    return GoldenRecordV1(
        golden_id=f"golden-v1-{number:04d}",
        schema_version=SCHEMA_VERSION,
        source=SourceRef(dataset_sha256=ctx.dataset_sha256, break_id=record.break_id),
        break_key=record.break_key,
        key_kind=record.key_kind,
        category=record.category,
        subtype=record.subtype,
        valid_date=record.valid_date,
        root_cause=record.root_cause_text,
        required_citations=_citations(documents),
        expected_proposed_action=ctx.labeling.subtype_actions[record.subtype],
        expected_cedar_verdict=verdict,
        verdict_provenance=PROVENANCE,
        verdict_basis=basis,
        expected_delta=None if delta is None else money_text(delta, record.delta_currency or ""),
        expected_delta_currency=record.delta_currency,
        expected_delta_days=record.delta_days,
        expected_fx_snapshot_id=record.fx_snapshot_id,
        evidence_doc_ids=tuple(sorted(d.doc_id for d in documents if not d.is_decoy)),
        decoy_doc_ids=tuple(sorted(d.doc_id for d in documents if d.is_decoy)),
        prompt_injection_doc_ids=tuple(
            sorted(d.doc_id for d in documents if d.has_prompt_injection)
        ),
    )


def _ref(path: Path) -> dict[str, CanonicalValue]:
    found = config_fingerprint(path)
    return {"id": found.id, "version": found.version, "sha256": found.sha256}


def build_golden(
    dataset: Path,
    *,
    n: int = 100,
    min_per_subtype: int = 6,
    seed: int = 42,
    labeling_path: Path = DEFAULT_LABELING,
    materiality_path: Path = DEFAULT_MATERIALITY,
) -> GoldenSet:
    run = _read_run(dataset)
    breaks = read_breaks_parquet(dataset / "manifest" / "breaks.parquet")
    filed: dict[str, list[DocumentRecord]] = defaultdict(list)
    for document in read_documents_parquet(dataset / "manifest" / "documents.parquet"):
        filed[document.break_id].append(document)
    ctx = _Context(
        dataset_sha256=run.dataset_sha256,
        fx=FxSnapshots.read(dataset / "reference" / "fx_snapshots.csv"),
        labeling=load_labeling(labeling_path),
        materiality=load_materiality(materiality_path),
    )
    chosen = select(breaks, n=n, min_per_subtype=min_per_subtype, seed=seed)
    records = tuple(
        golden_record(number, record, filed[record.break_id], ctx)
        for number, record in enumerate(chosen, 1)
    )
    source_dir = default_out(run.seed, run.rows).as_posix()
    source_run: dict[str, CanonicalValue] = {
        "schema_version": SOURCE_SCHEMA_VERSION,
        "run": {key: run.record[key] for key in _RUN_IDENTITY if key in run.record},
        "builder": {
            "n": n,
            "min_per_subtype": min_per_subtype,
            "seed": seed,
            "labeling": _ref(labeling_path),
            "materiality": _ref(materiality_path),
        },
        "rebuild": (
            f"uv run lp-chaos generate --seed {run.seed} --rows {run.rows} --force"
            f" && uv run lp-golden build --dataset {source_dir} --out evals/golden/v1"
            f" --n {n} --min-per-subtype {min_per_subtype} --seed {seed}"
        ),
    }
    return GoldenSet(records, source_run)


def jsonl_bytes(records: Sequence[GoldenRecordV1]) -> bytes:
    """One RFC 8785 line per record."""
    return b"".join(canonical_bytes(r.model_dump(mode="json")) + b"\n" for r in records)


def write_golden(golden: GoldenSet, out: Path, schema_text: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "golden.jsonl").write_bytes(jsonl_bytes(golden.records))
    (out / "golden.schema.json").write_text(schema_text, encoding="utf-8", newline="\n")
    (out / "source_run.json").write_bytes(canonical_bytes(dict(golden.source_run)) + b"\n")
