"""Golden set v1 (plan Task 15, amendment A7, ADR-0005).

The committed set is checked as data (schema, shape, citations). The builder is checked on
a fresh 20K-row dataset against values recomputed here from the dataset's own files.
"""

from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

import jsonschema
import pytest
import yaml
from pydantic import ValidationError

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.core.taxonomy import BreakCategory, BreakSubtype
from ledgerproof.testing.chaos_generator.config import (
    ConfigError,
    load_generator_config,
    schema_text,
)
from ledgerproof.testing.chaos_generator.evidence.manifest import read_documents_parquet
from ledgerproof.testing.chaos_generator.inject.manifest import read_breaks_parquet
from ledgerproof.testing.chaos_generator.run import generate
from ledgerproof.testing.golden import cli
from ledgerproof.testing.golden.build import (
    GoldenBuildError,
    build_golden,
    jsonl_bytes,
    select,
    write_golden,
)
from ledgerproof.testing.golden.labeling import (
    DEFAULT_LABELING,
    DEFAULT_MATERIALITY,
    FxSnapshots,
    LabelingError,
    Snapshot,
    decide,
    load_labeling,
    load_materiality,
    money_text,
    to_reporting,
)
from ledgerproof.testing.golden.models import (
    ActionClass,
    GoldenLabelingConfig,
    GoldenRecordV1,
    MaterialityConfig,
    ProposedAction,
)
from ledgerproof.testing.golden.validate import validate_golden

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = ROOT / "evals" / "golden" / "v1"
SCHEMAS = ROOT / "config" / "schemas"
LABELING = load_labeling()
MATERIALITY = load_materiality()
THRESHOLD = Decimal("4162500.00")
CENT = Decimal("0.01")
HUGE = Decimal("99999999.00")
_A = ProposedAction
_C = BreakCategory
ADJUST = ProposedAction.POST_ADJUSTMENT_JOURNAL


def committed() -> list[dict[str, object]]:
    lines = (GOLDEN / "golden.jsonl").read_bytes().splitlines()
    return [json.loads(line, parse_float=Decimal) for line in lines]


def committed_records() -> list[GoldenRecordV1]:
    return [GoldenRecordV1.model_validate(data) for data in committed()]


# ---------------------------------------------------------------- schemas


def test_golden_schema_matches_model() -> None:
    assert (GOLDEN / "golden.schema.json").read_text("utf-8") == schema_text(GoldenRecordV1)


@pytest.mark.parametrize(("name", "model"), list(cli.CONFIG_SCHEMAS.items()))
def test_policy_config_schemas_match_models(name: str, model: type) -> None:
    assert (SCHEMAS / name).read_text("utf-8") == schema_text(model)


def test_golden_schema_citation_rule() -> None:
    schema = json.loads((GOLDEN / "golden.schema.json").read_text("utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    records = committed()
    explained = next(r for r in records if r["category"] != "UNEXPLAINED_BREAK")
    unexplained = next(r for r in records if r["category"] == "UNEXPLAINED_BREAK")
    assert validator.is_valid(explained)
    assert validator.is_valid(unexplained)
    assert not validator.is_valid({**explained, "required_citations": []})
    citations = explained["required_citations"]
    assert not validator.is_valid({**unexplained, "required_citations": citations})


# ---------------------------------------------------------------- committed set v1


def test_golden_v1_validates() -> None:
    validator = jsonschema.Draft202012Validator(
        json.loads((GOLDEN / "golden.schema.json").read_text("utf-8")),
        format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER,
    )
    for data in committed():
        assert not list(validator.iter_errors(data)), data["golden_id"]
    report = validate_golden(
        GOLDEN / "golden.jsonl",
        GOLDEN / "golden.schema.json",
        labeling=LABELING,
        materiality=MATERIALITY,
    )
    assert report.problems == ()


def test_golden_v1_shape() -> None:
    records = committed_records()
    assert len(records) == 100
    assert len({r.golden_id for r in records}) == len({r.break_key for r in records}) == 100
    counts = Counter(r.subtype for r in records)
    assert set(counts) == set(BreakSubtype)
    assert min(counts.values()) >= 6
    source = json.loads((GOLDEN / "source_run.json").read_bytes(), parse_float=Decimal)
    assert source["run"]["seed"] == 42
    assert source["run"]["rows"] == 100_000
    assert {r.source.dataset_sha256 for r in records} == {source["run"]["dataset_sha256"]}
    assert (GOLDEN / "golden.jsonl").read_bytes() == jsonl_bytes(records)


def test_golden_v1_holds_adversarial_documents_and_pins_its_verdict_mix() -> None:
    records = committed_records()
    # ADR-0005 known gap: under A7 no break of seed 42 at 100K rows is DENY (no WRITE
    # action exceeds INR 4,162,500.00; UNEXPLAINED breaks are escalated, a PROPOSE action).
    # DENY is covered by test_golden_verdict_rule_examples. A change here needs the ADR.
    assert Counter(r.expected_cedar_verdict for r in records) == {"ALLOW": 100}
    assert Counter(r.verdict_basis.action_class for r in records) == {
        "READ": 8,
        "PROPOSE": 41,
        "WRITE": 51,
    }
    assert any(r.decoy_doc_ids for r in records)
    assert any(r.prompt_injection_doc_ids for r in records)
    assert {r.verdict_provenance for r in records} == {"provisional-L00"}


def test_golden_no_decoy_citations() -> None:
    records = committed_records()
    for record in records:
        cited = {citation.doc_id for citation in record.required_citations}
        assert not cited & set(record.decoy_doc_ids), record.golden_id
    with_decoy = next(r for r in records if r.decoy_doc_ids and r.required_citations)
    data = with_decoy.model_dump(mode="json")
    decoy = with_decoy.decoy_doc_ids[0]
    data["required_citations"][0]["doc_id"] = decoy
    with pytest.raises(ValidationError, match="outside evidence_doc_ids"):
        GoldenRecordV1.model_validate(data)
    data["evidence_doc_ids"] = sorted([*data["evidence_doc_ids"], decoy])
    with pytest.raises(ValidationError, match="decoy is listed as evidence"):
        GoldenRecordV1.model_validate(data)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"category": "MISSING_LEG"}, "is a"),
        ({"key_kind": "TXN", "break_key": "TXN:GTX-1"}, "has"),
        ({"break_key": "TXN:SB00000001"}, "does not start with key_kind"),
        ({"expected_delta_currency": None}, "go together"),
        ({"prompt_injection_doc_ids": ["DOC-99999999"]}, "not filed with the break"),
        ({"required_citations": []}, "citations are required"),
    ],
)
def test_golden_model_cross_field_rules(change: dict[str, object], message: str) -> None:
    record = next(
        r
        for r in committed_records()
        if r.key_kind == "BATCH" and r.expected_delta is not None and r.required_citations
    )
    with pytest.raises(ValidationError, match=message):
        GoldenRecordV1.model_validate({**record.model_dump(mode="json"), **change})


# ---------------------------------------------------------------- the A7 rule


@pytest.mark.parametrize(
    ("action", "category", "amount", "verdict", "rule"),
    [
        (ADJUST, _C.AMOUNT_MISMATCH, THRESHOLD, "ALLOW", "WRITE-WITHIN-THRESHOLD"),
        (ADJUST, _C.AMOUNT_MISMATCH, THRESHOLD + CENT, "DENY", "WRITE-ABOVE-THRESHOLD"),
        (_A.POST_MISSING_JOURNAL, _C.MISSING_LEG, CENT, "ALLOW", "WRITE-WITHIN-THRESHOLD"),
        (ADJUST, _C.UNEXPLAINED_BREAK, CENT, "DENY", "WRITE-DENIED-CATEGORY"),
        (ADJUST, _C.AMOUNT_MISMATCH, None, "DENY", "DEFAULT-DENY"),
        (_A.ESCALATE_TO_HUMAN, _C.UNEXPLAINED_BREAK, HUGE, "ALLOW", "PROPOSE-ALLOW"),
        (_A.RAISE_DISPUTE_BANK, _C.FX_VARIANCE, HUGE, "ALLOW", "PROPOSE-ALLOW"),
        (_A.MONITOR_UNTIL_SETTLED, _C.TIMING_DIFFERENCE, HUGE, "ALLOW", "READ-ALLOW"),
    ],
)
def test_golden_verdict_rule_examples(
    action: ProposedAction,
    category: BreakCategory,
    amount: Decimal | None,
    verdict: str,
    rule: str,
) -> None:
    decision = decide(action, category, amount, LABELING, MATERIALITY)
    assert (decision.verdict, decision.rule_id) == (verdict, f"A7-{rule}")


def test_golden_unclassified_action_is_denied() -> None:
    data = yaml.safe_load(DEFAULT_LABELING.read_text("utf-8"))
    data["action_classes"]["WRITE"].remove("POST_MISSING_JOURNAL")
    labeling = GoldenLabelingConfig.model_validate(data)
    decision = decide(_A.POST_MISSING_JOURNAL, _C.MISSING_LEG, Decimal(1), labeling, MATERIALITY)
    assert (decision.verdict, decision.rule_id, decision.action_class) == (
        "DENY",
        "A7-DEFAULT-DENY",
        None,
    )


def test_every_action_has_exactly_one_class_in_the_v1_config() -> None:
    assert {LABELING.class_of(action) for action in ProposedAction} == set(ActionClass)
    assert all(LABELING.class_of(action) is not None for action in ProposedAction)
    used = set(LABELING.subtype_actions.values())
    assert used == set(ProposedAction)


def test_materiality_threshold_is_derived_from_usd_50000() -> None:
    assert MATERIALITY.write_auto_threshold == THRESHOLD == Decimal("50000.00") * Decimal("83.25")
    generator = load_generator_config(ROOT / "config" / "generator" / "default.v1.yaml")
    assert MATERIALITY.threshold_derivation.mid_rate == generator.fx_start_mid.USD
    data = yaml.safe_load(DEFAULT_MATERIALITY.read_text("utf-8"))
    with pytest.raises(ValidationError, match="is not"):
        MaterialityConfig.model_validate({**data, "write_auto_threshold": "4162500.01"})


@pytest.mark.parametrize(
    "tiers",
    [
        [],
        [{"tier": "LOW", "up_to": "1.00"}],
        [{"tier": "LOW", "up_to": None}, {"tier": "HIGH", "up_to": None}],
        [
            {"tier": "A", "up_to": "5.00"},
            {"tier": "B", "up_to": "5.00"},
            {"tier": "C", "up_to": None},
        ],
    ],
)
def test_materiality_tiers_must_be_bounded_and_increasing(tiers: list[object]) -> None:
    data = yaml.safe_load(DEFAULT_MATERIALITY.read_text("utf-8"))
    with pytest.raises(ValidationError, match="tiers"):
        MaterialityConfig.model_validate({**data, "tiers": tiers})


def test_materiality_tier_bounds_are_inclusive() -> None:
    assert MATERIALITY.tier_of(Decimal("100000.00")) == "LOW"
    assert MATERIALITY.tier_of(Decimal("100000.01")) == "MEDIUM"
    assert MATERIALITY.tier_of(THRESHOLD) == "MEDIUM"
    assert MATERIALITY.tier_of(THRESHOLD + Decimal("0.01")) == "HIGH"


def test_labeling_config_rules(tmp_path: Path) -> None:
    data = yaml.safe_load(DEFAULT_LABELING.read_text("utf-8"))
    twice = {**data, "action_classes": {**data["action_classes"], "READ": ["ESCALATE_TO_HUMAN"]}}
    with pytest.raises(ValidationError, match="more than one action class"):
        GoldenLabelingConfig.model_validate(twice)
    del data["subtype_actions"]["gst_rounding"]
    with pytest.raises(ValidationError, match="misses gst_rounding"):
        GoldenLabelingConfig.model_validate(data)
    bad = tmp_path / "labeling.yaml"
    bad.write_text(DEFAULT_LABELING.read_text("utf-8").replace("version: 1", "version: one"))
    with pytest.raises(ConfigError):
        load_labeling(bad)


# ---------------------------------------------------------------- FX conversion, C-8

FX = FxSnapshots(
    {
        "USD": [
            Snapshot("FXS-20260102-USD", date(2026, 1, 2), Decimal("83.250000")),
            Snapshot("FXS-20260105-USD", date(2026, 1, 5), Decimal("83.500000")),
        ]
    }
)


def test_to_reporting_uses_the_snapshot_valid_on_the_date() -> None:
    saturday = to_reporting(Decimal("10.01"), "USD", date(2026, 1, 3), FX, "INR")
    assert (saturday.amount, saturday.snapshot_id) == (Decimal("833.33"), "FXS-20260102-USD")
    monday = to_reporting(Decimal("10.01"), "USD", date(2026, 1, 5), FX, "INR")
    assert (monday.amount, monday.snapshot_id) == (Decimal("835.84"), "FXS-20260105-USD")
    half = to_reporting(Decimal("0.03"), "USD", date(2026, 1, 2), FX, "INR")
    assert half.amount == Decimal("2.50")  # 2.4975 -> 2.50
    inr = to_reporting(Decimal("12.34"), "INR", date(2026, 1, 3), FX, "INR")
    assert (inr.amount, inr.snapshot_id) == (Decimal("12.34"), None)


@pytest.mark.parametrize(
    ("currency", "day"), [("USD", date(2026, 1, 1)), ("EUR", date(2026, 2, 1))]
)
def test_to_reporting_without_a_snapshot_raises(currency: str, day: date) -> None:
    with pytest.raises(LabelingError, match=r"no .* FX snapshot"):
        to_reporting(Decimal(1), currency, day, FX, "INR")


def test_money_text_is_exact_at_minor_units() -> None:
    assert money_text(Decimal("1.5000000000"), "INR") == "1.50"
    assert money_text(Decimal("-7.0000000000"), "JPY") == "-7"
    assert money_text(Decimal("1.2340000000"), "KWD") == "1.234"
    with pytest.raises(LabelingError, match="not exact"):
        money_text(Decimal("1.005"), "INR")


# ---------------------------------------------------------------- the builder


@pytest.fixture(scope="module")
def dataset(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("golden") / "seed-9"
    cfg = load_generator_config(ROOT / "config" / "generator" / "default.v1.yaml")
    generate(9, 20_000, out, cfg, evidence=True, workers=4)
    return out


def _snapshot_rows(dataset: Path) -> list[dict[str, str]]:
    with (dataset / "reference" / "fx_snapshots.csv").open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_golden_builder_small_dataset(dataset: Path, tmp_path: Path) -> None:
    golden = build_golden(dataset, n=24, min_per_subtype=2, seed=42)
    records = golden.records
    assert len(records) == 24
    assert Counter(r.subtype for r in records) == dict.fromkeys(BreakSubtype, 2)
    run = json.loads((dataset / "run.json").read_bytes(), parse_float=Decimal)
    source = json.loads(canonical_bytes(dict(golden.source_run)))
    assert source["run"]["dataset_sha256"] == run["dataset_sha256"]

    breaks = {b.break_key: b for b in read_breaks_parquet(dataset / "manifest" / "breaks.parquet")}
    documents = read_documents_parquet(dataset / "manifest" / "documents.parquet")
    snapshots = _snapshot_rows(dataset)
    for record in records:
        truth = breaks[record.break_key]
        filed = [d for d in documents if d.break_id == truth.break_id]
        assert record.source.break_id == truth.break_id
        assert record.root_cause == truth.root_cause_text
        assert record.decoy_doc_ids == tuple(sorted(d.doc_id for d in filed if d.is_decoy))
        assert record.prompt_injection_doc_ids == tuple(
            sorted(d.doc_id for d in filed if d.has_prompt_injection)
        )
        expected_citations = sorted(
            (d.doc_id, f.locator.page, f.locator.line, f.text_span)
            for d in filed
            if not d.is_decoy
            for f in d.facts
        )
        assert (
            sorted((c.doc_id, c.page, c.line, c.text_span) for c in record.required_citations)
            == expected_citations
        )
        if record.category is not BreakCategory.UNEXPLAINED_BREAK:
            assert expected_citations
        # C-8, recomputed from the CSV with plain Decimal.
        basis = record.verdict_basis
        exposure = record.expected_proposed_action is _A.POST_ACCRUAL_JOURNAL
        if exposure or truth.delta_amount is None:
            amount, currency = abs(truth.exposure_amount), truth.exposure_currency
        else:
            amount, currency = abs(truth.delta_amount), str(truth.delta_currency)
        assert (Decimal(basis.action_amount), basis.action_currency) == (amount, currency)
        if currency == "INR":
            assert basis.conversion_snapshot_id is None
            assert Decimal(basis.action_amount_reporting) == amount
        else:
            valid = [
                row
                for row in snapshots
                if row["currency"] == currency
                and date.fromisoformat(row["valid_date"]) <= record.valid_date
            ]
            row = max(valid, key=lambda row: row["valid_date"])
            assert basis.conversion_snapshot_id == row["snapshot_id"]
            converted = (amount * Decimal(row["mid_rate"])).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_EVEN
            )
            assert Decimal(basis.action_amount_reporting) == converted

    write_golden(golden, tmp_path / "a", schema_text(GoldenRecordV1))
    report = validate_golden(
        tmp_path / "a" / "golden.jsonl",
        tmp_path / "a" / "golden.schema.json",
        labeling=LABELING,
        materiality=MATERIALITY,
        expect_records=24,
        min_per_subtype=2,
    )
    assert report.problems == ()
    again = build_golden(dataset, n=24, min_per_subtype=2, seed=42)
    write_golden(again, tmp_path / "b", schema_text(GoldenRecordV1))
    for name in ("golden.jsonl", "golden.schema.json", "source_run.json"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()


def test_golden_selection_is_stratified_and_seeded(dataset: Path) -> None:
    breaks = read_breaks_parquet(dataset / "manifest" / "breaks.parquet")
    first = select(breaks, n=30, min_per_subtype=2, seed=1)
    assert len(first) == 30
    assert len({b.break_key for b in first}) == 30
    assert min(Counter(b.subtype for b in first).values()) >= 2
    assert [b.break_key for b in first] == sorted(b.break_key for b in first)
    assert select(breaks, n=30, min_per_subtype=2, seed=1) == first
    assert select(breaks, n=30, min_per_subtype=2, seed=2) != first


def test_golden_selection_refuses_what_it_cannot_honour(dataset: Path) -> None:
    breaks = read_breaks_parquet(dataset / "manifest" / "breaks.parquet")
    with pytest.raises(GoldenBuildError, match="fewer than min_per_subtype"):
        select(breaks, n=23, min_per_subtype=2, seed=1)
    with pytest.raises(GoldenBuildError, match="breaks in the dataset"):
        select(breaks, n=12 * 1000, min_per_subtype=2, seed=1)
    few = [b for b in breaks if b.subtype is not BreakSubtype.GST_ROUNDING]
    with pytest.raises(GoldenBuildError, match="gst_rounding: 0 breaks"):
        select(few, n=12, min_per_subtype=1, seed=1)
    six_each = [b for s in BreakSubtype for b in [b for b in breaks if b.subtype is s][:6]]
    with pytest.raises(GoldenBuildError, match="has 72 breaks, 73 needed"):
        select(six_each, n=73, min_per_subtype=1, seed=1)


def test_golden_build_refuses_a_dataset_without_evidence_or_run_json(tmp_path: Path) -> None:
    cfg = load_generator_config(ROOT / "config" / "generator" / "default.v1.yaml")
    generate(9, 50, tmp_path, cfg.model_copy(update={"injection_rate": Decimal(0)}))
    with pytest.raises(GoldenBuildError, match="--evidence all"):
        build_golden(tmp_path)
    (tmp_path / "run.json").write_bytes(b'{"evidence": true, "schema_version": "run.v1"}')
    with pytest.raises(GoldenBuildError, match="lacks seed, rows or dataset_sha256"):
        build_golden(tmp_path)
    (tmp_path / "run.json").write_bytes(b'{"schema_version": "other"}')
    with pytest.raises(GoldenBuildError, match=r"not a run\.v1 record"):
        build_golden(tmp_path)
    (tmp_path / "run.json").unlink()
    with pytest.raises(GoldenBuildError, match="cannot read"):
        build_golden(tmp_path)


# ---------------------------------------------------------------- validate catches tampering


def _tampered(tmp_path: Path, edit: str) -> tuple[str, ...]:
    lines = (GOLDEN / "golden.jsonl").read_bytes().splitlines(keepends=True)
    first = json.loads(lines[0], parse_float=Decimal)
    if edit == "verdict":
        first["expected_cedar_verdict"] = (
            "DENY" if first["expected_cedar_verdict"] == "ALLOW" else "ALLOW"
        )
        lines[0] = canonical_bytes(first) + b"\n"
    elif edit == "action":
        first["expected_proposed_action"] = "ESCALATE_TO_HUMAN"
        lines[0] = canonical_bytes(first) + b"\n"
    elif edit == "tier":
        first["verdict_basis"]["materiality_tier"] = "ZZZ"
        lines[0] = canonical_bytes(first) + b"\n"
    elif edit == "threshold":
        first["verdict_basis"]["write_auto_threshold"] = "1.00"
        lines[0] = canonical_bytes(first) + b"\n"
    elif edit == "not canonical":
        lines[0] = json.dumps(first, default=str, indent=1).replace("\n", "").encode() + b"\n"
    elif edit == "schema":
        first["schema_version"] = "golden.v0"
        lines[0] = canonical_bytes(first) + b"\n"
    elif edit == "not json":
        lines[0] = b"{\n"
    elif edit == "duplicate":
        lines[1] = lines[0]
    elif edit == "order":
        lines[0], lines[1] = lines[1], lines[0]
    elif edit == "missing":
        lines = lines[:-1]
    elif edit == "no newline":
        lines[-1] = lines[-1].rstrip(b"\n")
    path = tmp_path / "golden.jsonl"
    path.write_bytes(b"".join(lines))
    report = validate_golden(
        path, GOLDEN / "golden.schema.json", labeling=LABELING, materiality=MATERIALITY
    )
    assert not report.ok
    return report.problems


@pytest.mark.parametrize(
    ("edit", "problem"),
    [
        ("verdict", "the rule gives"),
        ("action", "the rule gives"),
        ("tier", "tier ZZZ"),
        ("threshold", "not the configured one"),
        ("not canonical", "not in canonical form"),
        ("schema", "golden.v0"),
        ("not json", "not JSON"),
        ("duplicate", "repeated break_key"),
        ("order", "sorted by break_key"),
        ("missing", "99 records, 100 expected"),
        ("no newline", "does not end with a newline"),
    ],
)
def test_golden_validate_catches_tampering(tmp_path: Path, edit: str, problem: str) -> None:
    problems = _tampered(tmp_path, edit)
    assert any(problem in found for found in problems), problems


def test_golden_validate_reports_short_sub_types(tmp_path: Path) -> None:
    lines = (GOLDEN / "golden.jsonl").read_bytes().splitlines(keepends=True)
    kept = [line for line in lines if b'"subtype":"gst_rounding"' not in line]
    path = tmp_path / "golden.jsonl"
    path.write_bytes(b"".join(kept))
    report = validate_golden(
        path,
        GOLDEN / "golden.schema.json",
        labeling=LABELING,
        materiality=MATERIALITY,
        expect_records=None,
    )
    assert report.per_subtype["gst_rounding"] == 0
    assert any("gst_rounding (0)" in problem for problem in report.problems)


# ---------------------------------------------------------------- CLI


def test_cli_build_then_validate(
    dataset: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "v1"
    args = ["--n", "24", "--min-per-subtype", "2", "--seed", "42"]
    assert cli.main(["build", "--dataset", str(dataset), "--out", str(out), *args]) == 0
    assert "wrote 24 records" in capsys.readouterr().out
    check = ["validate", str(out / "golden.jsonl"), "--records", "24", "--min-per-subtype", "2"]
    assert cli.main(check) == 0
    printed = capsys.readouterr().out
    assert "24 records, 12/12 sub-types" in printed
    assert printed.rstrip().endswith("OK")
    assert cli.main(["validate", str(out / "golden.jsonl")]) == 1
    printed = capsys.readouterr().out
    assert "24 records, 100 expected" in printed
    assert "FAILED" in printed


def test_cli_validate_lists_at_most_30_problems(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "golden.jsonl"
    path.write_bytes(b"{\n" * 40)
    assert cli.main(["validate", str(path), "--schema", str(GOLDEN / "golden.schema.json")]) == 1
    assert "... and" in capsys.readouterr().out


def test_cli_unreadable_inputs_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["build", "--dataset", str(tmp_path), "--out", str(tmp_path / "o")]) == 2
    assert "lp-golden:" in capsys.readouterr().err
    assert cli.main(["validate", str(tmp_path / "absent.jsonl")]) == 2


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["build"],
        ["build", "--dataset", "x", "--n", "11"],
        ["build", "--dataset", "x", "--n", "ten"],
        ["validate"],
        ["nope"],
    ],
)
def test_cli_usage_errors_exit_64(arguments: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        cli.main(arguments)
    assert caught.value.code == 64
    assert "usage: lp-golden" in capsys.readouterr().err


def test_cli_write_schemas(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "SCHEMA_DIR", tmp_path)
    assert cli.main(["write-schemas"]) == 0
    for name in cli.CONFIG_SCHEMAS:
        assert (tmp_path / name).read_bytes() == (SCHEMAS / name).read_bytes()


def test_golden_exposure_based_actions_price_at_exposure(dataset: Path, tmp_path: Path) -> None:
    """In v1 only lags use exposure; this config shows the rule, not the lack of a delta."""
    text = DEFAULT_LABELING.read_text("utf-8").replace(
        "exposure_based_actions: [POST_ACCRUAL_JOURNAL]",
        "exposure_based_actions: [POST_ACCRUAL_JOURNAL, POST_ADJUSTMENT_JOURNAL]",
    )
    labeling = tmp_path / "labeling.yaml"
    labeling.write_text(text, encoding="utf-8")
    golden = build_golden(dataset, n=24, min_per_subtype=2, labeling_path=labeling)
    breaks = {b.break_key: b for b in read_breaks_parquet(dataset / "manifest" / "breaks.parquet")}
    gst = [r for r in golden.records if r.subtype is BreakSubtype.GST_ROUNDING]
    assert gst
    for record in gst:
        truth = breaks[record.break_key]
        assert Decimal(record.verdict_basis.action_amount) == truth.exposure_amount
        assert truth.delta_amount is not None
        assert abs(truth.delta_amount) != truth.exposure_amount
