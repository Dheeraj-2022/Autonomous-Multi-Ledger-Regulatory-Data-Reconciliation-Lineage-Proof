"""The oracle on the hand-written casebook: every expected break, and nothing else.

The casebook's author worked the expected breaks out by hand from ADR-0002, without seeing
the oracle or the reference SQL. ``test_oracle_differential.py`` runs the SQL on the same
cases, so a case that passes here and there is agreed three ways.
"""

from __future__ import annotations

import re
from dataclasses import asdict, fields
from pathlib import Path

import pytest

from ledgerproof.core.taxonomy import CATEGORY_PRECEDENCE, SUBTYPE_CATEGORY, BreakSubtype
from ledgerproof.testing.casebook import CASES, ExpectedBreak, ExpectedFinding
from ledgerproof.testing.oracle import OracleBreak, OracleFinding, run_oracle

ROOT = Path(__file__).resolve().parents[3]
ADR = (ROOT / "docs" / "adr" / "0002-break-taxonomy-semantics.md").read_text(encoding="utf-8")
COLLISIONS = sorted(name for name in CASES if name.startswith("collision/"))


def found(name: str, root: Path) -> list[dict[str, object]]:
    CASES[name].write(root)
    return [asdict(item) for item in run_oracle(root)]


def expected(name: str) -> list[dict[str, object]]:
    return [asdict(item) for item in CASES[name].expected]


def test_expected_and_found_breaks_have_the_same_fields() -> None:
    assert [f.name for f in fields(ExpectedBreak)] == [f.name for f in fields(OracleBreak)]
    assert [f.name for f in fields(ExpectedFinding)] == [f.name for f in fields(OracleFinding)]


@pytest.mark.parametrize("name", sorted(CASES))
def test_oracle_finds_exactly_the_expected_breaks(name: str, tmp_path: Path) -> None:
    assert found(name, tmp_path) == expected(name)


@pytest.mark.parametrize("subtype", list(BreakSubtype), ids=lambda s: s.value)
def test_oracle_handcrafted(subtype: BreakSubtype, tmp_path: Path) -> None:
    """Plan Task 11: one hand-written dataset per sub-type gives one break of that sub-type."""
    (item,) = run_oracle_on(f"subtype/{subtype.value}", tmp_path)
    assert (item.subtype, item.category) == (subtype, SUBTYPE_CATEGORY[subtype])


def run_oracle_on(name: str, root: Path) -> tuple[OracleBreak, ...]:
    CASES[name].write(root)
    return run_oracle(root)


# ------------------------------------------------- the plan's named cases (Task 11)


def test_oracle_precedence_duplicate_beats_timing(tmp_path: Path) -> None:
    (item,) = run_oracle_on("collision/04", tmp_path)
    assert (item.category, item.subtype) == ("DUPLICATE_POSTING", "duplicate_bank_line")
    assert [f.category for f in item.contributing_findings] == [
        "DUPLICATE_POSTING",
        "TIMING_DIFFERENCE",
    ]


def test_oracle_unattributed_unbatched_refund_is_unexplained(tmp_path: Path) -> None:
    (item,) = run_oracle_on("edge/e1_refund_without_a_shortfall", tmp_path)
    assert (item.key_kind, item.batch_id, item.category) == ("TXN", None, "UNEXPLAINED_BREAK")
    assert [f.check_id for f in item.contributing_findings] == ["E1"]


def test_oracle_fx_at_exactly_25bps_is_clean(tmp_path: Path) -> None:
    assert run_oracle_on("edge/c4_at_exactly_25_bps", tmp_path) == ()
    assert len(run_oracle_on("edge/c4_just_above_25_bps", tmp_path / "above")) == 1


@pytest.mark.parametrize("name", sorted(n for n in CASES if n.startswith("clean/")))
def test_oracle_clean_handcrafted_zero_breaks(name: str, tmp_path: Path) -> None:
    assert run_oracle_on(name, tmp_path) == ()


# ---------------------------------------------------------------- collisions (condition 1)


def matrix() -> dict[str, tuple[list[str], str, str]]:
    """ADR 4.5: ``row -> (checks, winner first; category; sub-type)``, read from the ADR."""
    section = ADR[ADR.index("#### 4.5 ") : ADR.index("### 5. The 12 sub-types")]
    rows = {}
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not cells[0].isdigit():
            continue
        winner = re.match(r"([A-Z_]+) / `([^`]+)`", cells[-1])
        assert winner is not None, line
        rows[f"{int(cells[0]):02d}"] = (cells[-2].split(", "), winner.group(1), winner.group(2))
    return rows


def test_every_matrix_row_has_a_collision_case() -> None:
    rows = matrix()
    assert sorted(rows) == [f"{n:02d}" for n in range(1, 26)]
    assert [f"collision/{row}" for row in sorted(rows)] == COLLISIONS


@pytest.mark.parametrize("name", COLLISIONS)
def test_collision_winner_follows_c2_and_every_loser_is_kept(name: str, tmp_path: Path) -> None:
    checks, category, subtype = matrix()[name.removeprefix("collision/")]
    (item,) = run_oracle_on(name, tmp_path)
    assert [f.check_id for f in item.contributing_findings] == checks
    assert (item.category, item.subtype) == (category, subtype)
    # C-2, stated without the ADR table: no finding outranks the winner.
    ranks = [CATEGORY_PRECEDENCE.index(f.category) for f in item.contributing_findings]
    assert ranks == sorted(ranks)
    winner = item.contributing_findings[0]
    assert (item.category, item.subtype) == (winner.category, winner.subtype)
    assert (item.delta_amount, item.delta_currency, item.delta_days, item.fx_snapshot_id) == (
        winner.delta_amount,
        winner.delta_currency,
        winner.delta_days,
        winner.fx_snapshot_id,
    )
    assert len(item.contributing_findings) >= 2
