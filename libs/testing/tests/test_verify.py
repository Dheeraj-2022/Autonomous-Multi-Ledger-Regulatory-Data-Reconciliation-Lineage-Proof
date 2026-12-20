"""``lp-verify``: the oracle finds exactly the manifest, and says so when it does not.

The planted-break tests (amendment A10) prove that "0 extra, 0 missing" is a real result:
an unlabelled change in the ledgers is reported as extra, and a label with nothing behind
it as missing.
"""

from __future__ import annotations

import csv
import shutil
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from ledgerproof.core.taxonomy import BreakSubtype
from ledgerproof.testing.chaos_generator.config import GeneratorConfig, load_generator_config
from ledgerproof.testing.chaos_generator.inject.manifest import (
    read_breaks_parquet,
    write_breaks_parquet,
)
from ledgerproof.testing.chaos_generator.run import generate
from ledgerproof.testing.oracle import run_oracle
from ledgerproof.testing.verify import ManifestError, compare, read_manifest
from ledgerproof.testing.verify.cli import main

ROOT = Path(__file__).resolve().parents[3]
CFG = load_generator_config(ROOT / "config" / "generator" / "default.v1.yaml")
EVEN_MIX = {"INR": 2500, "USD": 2500, "EUR": 2500, "AED": 2500}


def config(**overrides: object) -> GeneratorConfig:
    return GeneratorConfig.model_validate({**CFG.model_dump(), **overrides})


SMALL = config(min_per_subtype=2, batch_size_buckets=((50, 90, 1),), currency_mix_bps=EVEN_MIX)


@pytest.fixture(scope="module")
def generated(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("verify") / "ds"
    generate(5, 4_000, out, SMALL)
    return out


@pytest.fixture
def dataset(generated: Path, tmp_path: Path) -> Path:
    """A copy the test may change."""
    return Path(shutil.copytree(generated, tmp_path / "ds"))


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or ()), list(reader)


def rewrite(path: Path, edit: Callable[[list[dict[str, str]]], list[dict[str, str]]]) -> None:
    columns, rows = read_csv(path)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(edit(rows))


# ---------------------------------------------------------------- recall 100 %, extra 0


@pytest.mark.parametrize("subtype", list(BreakSubtype), ids=lambda s: s.value)
def test_injection_single_subtype(subtype: BreakSubtype, tmp_path: Path) -> None:
    cfg = config(
        only_subtypes=(subtype.value,),
        min_per_subtype=4,
        batch_size_buckets=((50, 90, 1),),
        currency_mix_bps=EVEN_MIX,
    )
    summary = generate(21, 3_000, tmp_path, cfg)
    labels = read_manifest(tmp_path)
    assert len(labels) == summary.breaks[subtype.value] >= 4
    result = compare(labels, run_oracle(tmp_path))
    assert (result.missing, result.extra, result.mismatched) == ((), (), ())


def test_manifest_completeness_all_subtypes_20k(tmp_path: Path) -> None:
    generate(42, 20_000, tmp_path, config(min_per_subtype=3))
    labels = read_manifest(tmp_path)
    assert {label.subtype for label in labels} == set(BreakSubtype)
    result = compare(labels, run_oracle(tmp_path))
    assert (result.missing, result.extra, result.mismatched) == ((), (), ())
    assert result.labelled == result.found == 100


def test_cli_exits_zero_on_an_exact_match(
    generated: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--dataset", str(generated)]) == 0
    out = capsys.readouterr().out
    assert out.endswith("recall 100.0 %, missing 0, extra 0, mismatched 0\n")
    assert all(subtype.value in out for subtype in BreakSubtype)


# ---------------------------------------------------------------- planted breaks (A10)


def plant_bank_amount(dataset: Path) -> str:
    """Add 1.00 to one clean INR credit at bank B; keep the running balances right."""
    touched = {r.batch_id for r in read_breaks_parquet(dataset / "manifest" / "breaks.parquet")}
    files = sorted((dataset / "ledgers" / "bank").glob("bank_b_*.csv"))
    planted: list[str] = []

    def edit(rows: list[dict[str, str]]) -> list[dict[str, str]]:
        for row in rows:
            if not planted and not row["orig_currency"] and row["settlement_ref"] not in touched:
                planted.append(row["settlement_ref"])
                row["amount"] = str(Decimal(row["amount"]) + Decimal("1.00"))
            if planted:
                row["running_balance"] = str(Decimal(row["running_balance"]) + Decimal("1.00"))
        return rows

    for path in files:
        rewrite(path, edit)
    (batch_id,) = planted
    return f"BATCH:{batch_id}"


def plant_missing_journal(dataset: Path) -> str:
    """Delete the GL journal of one gateway row no break touches."""
    touched = {
        ref
        for record in read_breaks_parquet(dataset / "manifest" / "breaks.parquet")
        for ref in record.touched_refs
    }
    path = min((dataset / "ledgers" / "erp").glob("*.csv"))
    _, rows = read_csv(path)
    victim = next(
        row["reference"]
        for row in rows
        if row["journal_type"] == "GATEWAY_TXN" and row["reference"] not in touched
    )
    rewrite(path, lambda lines: [row for row in lines if row["reference"] != victim])
    return f"TXN:{victim}"


def test_verify_planted_unlabelled_break_reported_as_extra(
    dataset: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    planted = sorted([plant_bank_amount(dataset), plant_missing_journal(dataset)])
    result = compare(read_manifest(dataset), run_oracle(dataset))
    assert [item.break_key for item in result.extra] == planted
    assert (result.missing, result.mismatched) == ((), ())
    assert main(["--dataset", str(dataset)]) == 1
    out = capsys.readouterr().out
    assert all(f"extra       {key} " in out for key in planted)
    assert out.endswith("recall 100.0 %, missing 0, extra 2, mismatched 0\n")


def test_verify_fabricated_label_reported_as_missing(
    dataset: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = dataset / "manifest" / "breaks.parquet"
    records = read_breaks_parquet(path)
    real = next(r for r in records if r.subtype is BreakSubtype.MISSING_GL_LEG)
    fake = replace(real, break_id="gt-999999", break_key="TXN:GTX9999999999")
    write_breaks_parquet([*records, fake], path)
    assert main(["--dataset", str(dataset)]) == 1
    out = capsys.readouterr().out
    assert "missing     TXN:GTX9999999999 missing_gl_leg" in out
    assert out.endswith("recall 96.0 %, missing 1, extra 0, mismatched 0\n")  # 24 of 25


def test_verify_wrong_label_reported_as_mismatched(
    dataset: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = dataset / "manifest" / "breaks.parquet"
    first, *rest = read_breaks_parquet(path)
    write_breaks_parquet([replace(first, batch_id="SB99999999"), *rest], path)
    assert main(["--dataset", str(dataset)]) == 1
    out = capsys.readouterr().out
    assert f"mismatched  {first.break_key} batch_id: labelled 'SB99999999'" in out
    assert out.endswith("recall 100.0 %, missing 0, extra 0, mismatched 1\n")


def test_every_label_field_is_compared(generated: Path) -> None:
    """A wrong value in any one column is a mismatch; Decimals compare by value."""
    labels = read_manifest(generated)
    label = next(item for item in labels if item.subtype is BreakSubtype.FX_SNAPSHOT_MISMATCH)
    assert label.delta_amount is not None
    rescaled = replace(label, delta_amount=label.delta_amount.quantize(Decimal("0.01")))
    assert compare([label], [rescaled]).is_exact
    finding = replace(label.contributing_findings[0], check_id="D4")
    changes: dict[str, object] = {
        "key_kind": "TXN",
        "category": "UNEXPLAINED_BREAK",
        "subtype": "gst_rounding",
        "batch_id": None,
        "valid_date": None,
        "gateway_txn_ids": (),
        "bank_line_refs": (),
        "gl_line_refs": (),
        "delta_amount": label.delta_amount + Decimal("0.01"),
        "delta_currency": "USD",
        "delta_days": 1,
        "fx_snapshot_id": None,
        "contributing_findings": (finding,),
    }
    assert {"break_key", *changes} == set(type(label).__dataclass_fields__)
    for field, value in changes.items():
        altered = replace(label, **{field: value})  # type: ignore[arg-type]
        result = compare([label], [altered])
        assert [d.field for d in result.mismatched] == [field]


def test_long_difference_lists_are_cut(dataset: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_breaks_parquet([], dataset / "manifest" / "breaks.parquet")
    assert main(["--dataset", str(dataset)]) == 1
    out = capsys.readouterr().out
    assert "... and 4 more" in out  # 24 breaks, 20 listed
    assert out.endswith("recall n/a (no labels), missing 0, extra 24, mismatched 0\n")


# ---------------------------------------------------------------- refusals


def test_unreadable_manifests_are_errors(dataset: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = dataset / "manifest" / "breaks.parquet"
    table = pq.read_table(path)

    def refuse(match: str) -> None:
        with pytest.raises(ManifestError, match=match):
            read_manifest(dataset)

    pq.write_table(table.drop_columns(["delta_days"]), path)
    refuse("no column delta_days")
    index = table.schema.get_field_index("delta_amount")
    floats = pa.array([None] * table.num_rows, pa.float64())
    pq.write_table(table.set_column(index, "delta_amount", floats), path)
    refuse("not decimal128")
    index = table.schema.get_field_index("category")
    names = pa.array(["NOT_A_CATEGORY"] * table.num_rows)
    pq.write_table(table.set_column(index, "category", names), path)
    refuse("invalid label")
    pq.write_table(pa.concat_tables([table, table]), path)
    refuse("twice")
    path.write_bytes(b"not parquet")
    refuse("cannot read")
    path.unlink()
    assert main(["--dataset", str(dataset)]) == 2
    assert "breaks.parquet" in capsys.readouterr().err


def test_contract_violation_exits_two(dataset: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (dataset / "reference" / "fx_snapshots.csv").unlink()
    assert main(["--dataset", str(dataset)]) == 2
    assert "fx_snapshots.csv" in capsys.readouterr().err


def test_usage_error_exits_64(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main([])
    assert caught.value.code == 64
    assert "--dataset" in capsys.readouterr().err
