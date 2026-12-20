"""Break taxonomy constants, checked against the documents they come from.

C-1/C-2 are read from the constitution, the 12 sub-type names from the L00 brief, and the
sub-type -> (category, key kind) table and the SQL precedence list from ADR-0002. Editing
either side alone fails here.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from ledgerproof.core.taxonomy import (
    CATEGORY_PRECEDENCE,
    SUBTYPE_CATEGORY,
    SUBTYPE_KEY_KIND,
    BreakCategory,
    BreakSubtype,
    KeyKind,
    highest_precedence,
)

ROOT = Path(__file__).resolve().parents[3]
CONSTITUTION = (ROOT / ".claude" / "claude.md").read_text(encoding="utf-8")
BRIEF = (ROOT / "docs" / "plans" / "L00-spec.md").read_text(encoding="utf-8")
ADR = (ROOT / "docs" / "adr" / "0002-break-taxonomy-semantics.md").read_text(encoding="utf-8")
UPPER_SNAKE = re.compile(r"\b[A-Z]+(?:_[A-Z]+)+\b")


def clause(label: str, next_label: str) -> str:
    start = CONSTITUTION.index(f"- {label} ")
    return CONSTITUTION[start : CONSTITUTION.index(f"- {next_label} ", start)]


def adr_table() -> dict[str, tuple[str, str]]:
    section = ADR[ADR.index("### 5. The 12 sub-types") : ADR.index("**Generator obligations.**")]
    rows: dict[str, tuple[str, str]] = {}
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and cells[0] in {s.value for s in BreakSubtype}:
            rows[cells[0]] = (cells[1], cells[2])
    return rows


def test_exactly_seven_categories_as_in_c1() -> None:
    assert [c.value for c in BreakCategory] == UPPER_SNAKE.findall(clause("C-1", "C-2"))
    assert len(BreakCategory) == 7


def test_precedence_is_c2_verbatim() -> None:
    assert [c.value for c in CATEGORY_PRECEDENCE] == UPPER_SNAKE.findall(clause("C-2", "C-3"))
    assert set(CATEGORY_PRECEDENCE) == set(BreakCategory)


def test_exactly_twelve_subtypes_spelled_as_in_the_brief() -> None:
    names = re.findall(
        r"\b(?:settlement|mdr|gst|fx|duplicate|missing|partial|unexplained)_[A-Za-z0-9_+]+",
        BRIEF,
    )
    assert [s.value for s in BreakSubtype] == names
    assert len(BreakSubtype) == 12


def test_every_subtype_maps_to_exactly_one_category_and_key_kind() -> None:
    assert set(SUBTYPE_CATEGORY) == set(BreakSubtype)
    assert set(SUBTYPE_KEY_KIND) == set(BreakSubtype)
    assert all(isinstance(c, BreakCategory) for c in SUBTYPE_CATEGORY.values())
    assert all(isinstance(k, KeyKind) for k in SUBTYPE_KEY_KIND.values())


def test_every_category_is_reachable_from_some_subtype() -> None:
    assert set(SUBTYPE_CATEGORY.values()) == set(BreakCategory)


def test_mapping_matches_adr_0002_section_5() -> None:
    table = adr_table()
    assert len(table) == 12
    for subtype in BreakSubtype:
        assert (SUBTYPE_CATEGORY[subtype].value, SUBTYPE_KEY_KIND[subtype].value) == (
            table[subtype.value]
        ), subtype


def test_adr_0002_reference_sql_ranks_categories_in_c2_order() -> None:
    ranking = ADR[ADR.index("list_position([") : ADR.index("], category)")]
    assert re.findall(r"'([A-Z_]+)'", ranking) == [c.value for c in CATEGORY_PRECEDENCE]


def test_key_kind_split_is_eight_batch_four_txn() -> None:
    kinds = list(SUBTYPE_KEY_KIND.values())
    assert (kinds.count(KeyKind.BATCH), kinds.count(KeyKind.TXN)) == (8, 4)


def test_tables_are_read_only() -> None:
    with pytest.raises(TypeError):
        SUBTYPE_CATEGORY[BreakSubtype.GST_ROUNDING] = BreakCategory.FX_VARIANCE  # type: ignore[index]
    with pytest.raises(TypeError):
        SUBTYPE_KEY_KIND[BreakSubtype.GST_ROUNDING] = KeyKind.BATCH  # type: ignore[index]


def test_highest_precedence_follows_c2() -> None:
    assert (
        highest_precedence([BreakCategory.UNEXPLAINED_BREAK, BreakCategory.MISSING_LEG])
        is BreakCategory.MISSING_LEG
    )
    assert highest_precedence(reversed(CATEGORY_PRECEDENCE)) is BreakCategory.DUPLICATE_POSTING
    for category in BreakCategory:
        assert highest_precedence([category, BreakCategory.UNEXPLAINED_BREAK]) is category


def test_highest_precedence_requires_at_least_one_category() -> None:
    with pytest.raises(ValueError, match="at least one"):
        highest_precedence([])
