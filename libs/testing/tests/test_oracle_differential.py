"""ADR-0002's reference SQL and the independent oracle must agree (A4 owner condition 2).

The SQL is read from the ADR itself (section 6), so this runs the normative text, not a
copy of it. The oracle was written by a separate author who never saw that SQL. Agreement
is checked on every field of every break, including each contributing finding:

* every casebook case (hand-written by a third author: the 12 sub-types, the 25 collision
  rows of ADR 4.5, the fallback checks, edges, clean data);
* generated datasets for seeds 1-20 with every sub-type injected (odd seeds: the default
  currency mix; even seeds: an even mix, so every foreign currency is present).

Datasets that violate the contract are not compared: the SQL does not re-check it (ADR 6).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

import duckdb
import pytest
import yaml

from ledgerproof.core.taxonomy import BreakSubtype
from ledgerproof.testing.casebook import CASES
from ledgerproof.testing.chaos_generator.config import GeneratorConfig, load_generator_config
from ledgerproof.testing.chaos_generator.run import generate
from ledgerproof.testing.oracle import OracleBreak, run_oracle

ROOT = Path(__file__).resolve().parents[3]
ADR = ROOT / "docs" / "adr" / "0002-break-taxonomy-semantics.md"
TOLERANCES = ROOT / "config" / "recon" / "tolerances.v1.yaml"
DEFAULT_CFG = load_generator_config(ROOT / "config" / "generator" / "default.v1.yaml")
SMALL_CFG = GeneratorConfig.model_validate(
    {
        **DEFAULT_CFG.model_dump(),
        "min_per_subtype": 2,
        "batch_size_buckets": ((50, 90, 1),),
    }
)
EVEN_MIX_CFG = GeneratorConfig.model_validate(
    {
        **SMALL_CFG.model_dump(),
        "currency_mix_bps": {"INR": 2500, "USD": 2500, "EUR": 2500, "AED": 2500},
    }
)
SEEDS = range(1, 21)
SEED_ROWS = 4_000
SQL_BLOCK = re.compile(r"```sql\n(.*?)```", re.DOTALL)
SET_VARIABLE = re.compile(r"^SET VARIABLE (\w+) = \d+;", re.MULTILINE)


class Finding(NamedTuple):
    check_id: str
    category: str
    subtype: str
    delta_amount: Decimal | None
    delta_currency: str | None
    delta_days: int | None
    fx_snapshot_id: str | None


class Break(NamedTuple):
    break_key: str
    key_kind: str
    category: str
    subtype: str
    batch_id: str | None
    valid_date: date
    gateway_txn_ids: tuple[str, ...]
    bank_line_refs: tuple[str, ...]
    gl_line_refs: tuple[str, ...]
    delta_amount: Decimal | None
    delta_currency: str | None
    delta_days: int | None
    fx_snapshot_id: str | None
    contributing_findings: tuple[Finding, ...]


def reference_sql(text: str | None = None) -> list[str]:
    """The SQL blocks of ADR-0002 section 6 (``text``: the ADR, or a changed copy of it)."""
    text = ADR.read_text(encoding="utf-8") if text is None else text
    section = text[text.index("### 6. Reference SQL") : text.index("## Options considered")]
    return SQL_BLOCK.findall(section)


def _decimal(value: object) -> Decimal | None:
    """SQL DECIMAL(38,10) and the oracle's minor-unit Decimals: == compares by value."""
    if value is None:
        return None
    assert isinstance(value, Decimal), value
    return value


def run_reference_sql(root: Path, adr_text: str | None = None) -> list[Break]:
    settings, *script = reference_sql(adr_text)
    tolerances = yaml.safe_load((root / "run" / "tolerances.config.yaml").read_text("utf-8"))
    keys = set(SET_VARIABLE.findall(settings)) - {"gst_bps"}
    assert keys == set(tolerances) - {"config_id", "version"}, "ADR 6.1 vs tolerances file"
    con = duckdb.connect()
    try:
        con.execute("SET file_search_path = ?", [str(root)])
        con.execute(settings)
        for key in sorted(keys):  # the dataset's own tolerances, not the ADR defaults
            con.execute(f"SET VARIABLE {key} = {int(tolerances[key])}")
        result = None
        for block in script:
            result = con.execute(block)
        assert result is not None
        columns = [d[0] for d in result.description]
        rows = [dict(zip(columns, row, strict=True)) for row in result.fetchall()]
    finally:
        con.close()
    return [_from_sql(row) for row in rows]


def _from_sql(row: Mapping[str, object]) -> Break:
    findings = row["contributing_findings"]
    assert isinstance(findings, list)
    return Break(
        break_key=str(row["break_key"]),
        key_kind=str(row["key_kind"]),
        category=str(row["category"]),
        subtype=str(row["subtype"]),
        batch_id=None if row["batch_id"] is None else str(row["batch_id"]),
        valid_date=_date(row["valid_date"]),
        gateway_txn_ids=_strings(row["gateway_txn_ids"]),
        bank_line_refs=_strings(row["bank_line_refs"]),
        gl_line_refs=_strings(row["gl_line_refs"]),
        delta_amount=_decimal(row["delta_amount"]),
        delta_currency=_optional_str(row["delta_currency"]),
        delta_days=_optional_int(row["delta_days"]),
        fx_snapshot_id=_optional_str(row["fx_snapshot_id"]),
        contributing_findings=tuple(
            Finding(
                check_id=str(f["check_id"]),
                category=str(f["category"]),
                subtype=str(f["subtype"]),
                delta_amount=_decimal(f["delta_amount"]),
                delta_currency=_optional_str(f["delta_currency"]),
                delta_days=_optional_int(f["delta_days"]),
                fx_snapshot_id=_optional_str(f["fx_snapshot_id"]),
            )
            for f in findings
        ),
    )


def _from_oracle(b: OracleBreak) -> Break:
    return Break(
        break_key=b.break_key,
        key_kind=str(b.key_kind),
        category=str(b.category),
        subtype=str(b.subtype),
        batch_id=b.batch_id,
        valid_date=b.valid_date,
        gateway_txn_ids=b.gateway_txn_ids,
        bank_line_refs=b.bank_line_refs,
        gl_line_refs=b.gl_line_refs,
        delta_amount=_decimal(b.delta_amount),
        delta_currency=b.delta_currency,
        delta_days=b.delta_days,
        fx_snapshot_id=b.fx_snapshot_id,
        contributing_findings=tuple(
            Finding(
                check_id=f.check_id,
                category=str(f.category),
                subtype=str(f.subtype),
                delta_amount=_decimal(f.delta_amount),
                delta_currency=f.delta_currency,
                delta_days=f.delta_days,
                fx_snapshot_id=f.fx_snapshot_id,
            )
            for f in b.contributing_findings
        ),
    )


def _date(value: object) -> date:
    assert isinstance(value, date), value
    return value


def _strings(value: object) -> tuple[str, ...]:
    assert isinstance(value, list), value
    return tuple(str(v) for v in value)


def _optional_str(value: object) -> str | None:
    return None if value is None else str(value)


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    assert isinstance(value, int), value
    return value


def assert_agree(sql: Iterable[Break], oracle: Iterable[Break]) -> None:
    by_sql = {b.break_key: b for b in sql}
    by_oracle = {b.break_key: b for b in oracle}
    assert sorted(by_sql) == sorted(by_oracle), "different break keys"
    for key in sorted(by_sql):
        assert by_sql[key] == by_oracle[key], key


def test_the_adr_holds_the_reference_sql() -> None:
    blocks = reference_sql()
    assert len(blocks) == 8
    assert blocks[-1].rstrip().endswith("SELECT * FROM breaks ORDER BY break_key;")


@pytest.mark.parametrize("name", sorted(CASES))
def test_reference_sql_and_oracle_agree_on_casebook_case(name: str, tmp_path: Path) -> None:
    CASES[name].write(tmp_path)
    assert_agree(run_reference_sql(tmp_path), [_from_oracle(b) for b in run_oracle(tmp_path)])


def test_casebook_comparison_covers_every_collision_row() -> None:
    collisions = [name for name in sorted(CASES) if name.startswith("collision/")]
    assert len(collisions) == 25


@pytest.fixture(scope="module", params=SEEDS, ids=lambda seed: f"seed-{seed}")
def seed_dataset(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    seed: int = request.param
    out = tmp_path_factory.mktemp(f"seed-{seed}") / "dataset"
    cfg = SMALL_CFG if seed % 2 else EVEN_MIX_CFG
    generate(seed, SEED_ROWS, out, cfg, tolerances_path=TOLERANCES)
    return out


def test_reference_sql_and_oracle_agree_on_generated_seed(seed_dataset: Path) -> None:
    sql = run_reference_sql(seed_dataset)
    assert {b.subtype for b in sql} == {subtype.value for subtype in BreakSubtype}
    assert_agree(sql, [_from_oracle(b) for b in run_oracle(seed_dataset)])


def test_the_comparison_detects_a_changed_rule(tmp_path: Path) -> None:
    """Agreement means something only if a wrong rule disagrees. Ranking AMOUNT_MISMATCH
    above DUPLICATE_POSTING in the SQL flips the winner of collision row 21 (C2 with C5)."""
    original = ADR.read_text(encoding="utf-8")
    old_first, old_sixth = "['DUPLICATE_POSTING',", "'FEE_OR_TAX_VARIANCE', 'AMOUNT_MISMATCH',"
    assert original.count(old_first) == original.count(old_sixth) == 1
    changed = original.replace(old_first, "['AMOUNT_MISMATCH', 'DUPLICATE_POSTING',")
    changed = changed.replace(old_sixth, "'FEE_OR_TAX_VARIANCE',")
    CASES["collision/21"].write(tmp_path)
    oracle = [_from_oracle(b) for b in run_oracle(tmp_path)]
    assert_agree(run_reference_sql(tmp_path), oracle)
    (wrong,) = run_reference_sql(tmp_path, changed)
    assert (wrong.subtype, wrong.contributing_findings[0].check_id) == (
        "partial_refund_netted",
        "C5",
    )
    with pytest.raises(AssertionError):
        assert_agree([wrong], oracle)
