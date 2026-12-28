"""Captured totals and the completeness verdict (F7; AT-6, AT-7). No stack needed.

``captured_totals`` sums typed rows in DuckDB over ``DECIMAL(38,0)``; ``judge`` compares them
with what the source states, exactly. A verdict never holds an amount.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from fractions import Fraction

import pyarrow as pa
import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerproof.ingestion.capture.totals import (
    CompletenessVerdict,
    Total,
    VerdictReason,
    captured_totals,
    judge,
)
from ledgerproof.ingestion.connector.base import ControlTotal
from ledgerproof.ingestion.contract.model import ContractField, SourceContract
from ledgerproof.ingestion.decode.reference import arrow_schema
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.states import Completeness, Independence

OBJ = "journal_lines"
BALANCE = Independence.LEDGER_BALANCE
AGGREGATE = Independence.SOURCE_AGGREGATE


def field(name: str, kind: str = "text", role: str | None = None, **more: object) -> ContractField:
    return ContractField.model_validate(
        {"name": name, "type": kind, "nullable": False, "role": role, **more}
    )


CONTRACT = SourceContract(
    object=OBJ,
    version=1,
    fields=(
        field("entry_id"),
        field("legal_entity", role="entity"),
        field("ledger", role="ledger"),
        field("period", role="period"),
        field("currency", role="currency"),
        field("side", role="side"),
        field("amount", "amount", role="amount", currency_field="currency"),
    ),
    native_key=("entry_id",),
)

Line = tuple[str, str, int, int]  # entity, side, unscaled, scale (ledger GL, period 2026-11, INR)


def rows(lines: Sequence[Line], currency: str = "INR") -> pa.Table:
    schema = arrow_schema(CONTRACT)
    columns: dict[str, list[object]] = {name: [] for name in schema.names}
    for number, (entity, side, unscaled, scale) in enumerate(lines):
        values: dict[str, object] = {
            "entry_id": f"E{number}",
            "legal_entity": entity,
            "ledger": "GL",
            "period": "2026-11",
            "currency": currency,
            "side": side,
            "amount": Decimal(unscaled),
            "amount__scale": scale,
            "_lp_offset": number,
            "_lp_length": 1,
            "_lp_native_key": b"k",
            "_lp_missing": [],
        }
        for name in schema.names:
            columns[name].append(values[name])
    return pa.Table.from_arrays([pa.array(columns[f.name], f.type) for f in schema], schema=schema)


def stated(
    name: str,
    unscaled: int,
    *,
    entity: str = "IN01",
    currency: str | None = "INR",
    scale: int = 2,
    grade: Independence = BALANCE,
) -> ControlTotal:
    return ControlTotal(
        total_name=name,  # type: ignore[arg-type]
        independence=grade,
        legal_entity=entity,
        ledger="GL",
        period="2026-11",
        currency=currency,
        unscaled=unscaled,
        scale=scale,
    )


def count(lines: int, entity: str = "IN01") -> ControlTotal:
    return stated("line_count", lines, entity=entity, currency=None, scale=0, grade=AGGREGATE)


def verdict(
    expected: Sequence[ControlTotal],
    captured: Sequence[Total],
    *,
    records: int | None = None,
    rejected: int = 0,
    quarantined: int = 0,
    offered: bool = True,
) -> CompletenessVerdict:
    lines = sum(t.unscaled for t in captured if t.total_name == "line_count")
    return judge(
        OBJ,
        expected,
        captured,
        records=lines if records is None else records,
        rejected=rejected,
        quarantined=quarantined,
        totals_offered=offered,
    )


# ---------------------------------------------------------------- captured_totals


def test_captured_totals_split_sides_and_count_lines() -> None:
    found = captured_totals(rows([("IN01", "D", 110, 2), ("IN01", "C", 110, 2)]), CONTRACT)
    assert found == (  # in key order
        Total("credit", "IN01", "GL", "2026-11", "INR", 110, 2),
        Total("debit", "IN01", "GL", "2026-11", "INR", 110, 2),
        Total("line_count", "IN01", "GL", "2026-11", None, 2, 0),
    )


def test_totals_align_mixed_scales() -> None:
    # 1.1 at scale 1 and 0.05 at scale 2 in one column: 1.15 exactly, at the larger scale.
    found = captured_totals(rows([("IN01", "D", 11, 1), ("IN01", "D", 5, 2)]), CONTRACT)
    assert Total("debit", "IN01", "GL", "2026-11", "INR", 115, 2) in found
    expected = [stated("debit", 1150, scale=3), stated("credit", 0), count(2)]
    assert verdict(expected, found).status is Completeness.COMPLETE


def test_sum_beyond_38_digits_is_exact() -> None:
    big = 10**38 - 1
    found = captured_totals(rows([("IN01", "D", big, 0), ("IN01", "D", big, 0)]), CONTRACT)
    assert Total("debit", "IN01", "GL", "2026-11", "INR", 2 * big, 0) in found


def test_captured_totals_of_no_rows_are_empty() -> None:
    assert captured_totals(rows([]), CONTRACT) == ()


def test_unknown_side_is_refused_without_its_value() -> None:
    with pytest.raises(IngestError) as caught:
        captured_totals(rows([("IN01", "X-secret", 1, 0)]), CONTRACT)
    assert caught.value.code is ReasonCode.SIDE_UNRECOGNISED
    assert "secret" not in str(caught.value)


def test_a_contract_without_scope_roles_is_refused() -> None:
    bare = SourceContract(object=OBJ, version=1, fields=(field("k"),), native_key=("k",))
    table = pa.table({"k": pa.array(["a"])})
    with pytest.raises(IngestError) as caught:
        captured_totals(table, bare)
    assert caught.value.code is ReasonCode.CONTRACT_ROLE_MISSING


def test_a_contract_without_amounts_counts_lines_only() -> None:
    scoped = SourceContract(
        object=OBJ,
        version=1,
        fields=(
            field("k"),
            field("legal_entity", role="entity"),
            field("ledger", role="ledger"),
            field("period", role="period"),
        ),
        native_key=("k",),
    )
    table = pa.table(
        {
            "k": ["a", "b"],
            "legal_entity": ["IN01", "IN01"],
            "ledger": ["GL", "GL"],
            "period": ["2026-11", "2026-11"],
        }
    )
    assert captured_totals(table, scoped) == (
        Total("line_count", "IN01", "GL", "2026-11", None, 2, 0),
    )


# ---------------------------------------------------------------- judge


def balanced(entity: str = "IN01") -> tuple[list[ControlTotal], tuple[Total, ...]]:
    lines = [(entity, "D", 110, 2), (entity, "C", 110, 2)]
    expected = [stated("debit", 110, entity=entity), stated("credit", 110, entity=entity)]
    return [*expected, count(2, entity)], captured_totals(rows(lines), CONTRACT)


def test_matching_totals_are_complete_with_the_weakest_grade() -> None:
    expected, captured = balanced()
    result = verdict(expected, captured)
    assert (result.status, result.reason, result.differences) == (
        Completeness.COMPLETE,
        VerdictReason.MATCHED,
        (),
    )
    assert result.grade is BALANCE
    weaker = [t.model_copy(update={"independence": AGGREGATE}) for t in expected]
    assert verdict(weaker, captured).grade is AGGREGATE
    trailer = [t.model_copy(update={"independence": Independence.FILE_TRAILER}) for t in expected]
    assert verdict(trailer, captured).grade is Independence.FILE_TRAILER


def test_dropped_row_is_incomplete() -> None:
    expected, _ = balanced()
    captured = captured_totals(rows([("IN01", "D", 110, 2)]), CONTRACT)
    result = verdict(expected, captured)
    assert (result.status, result.reason) == (Completeness.INCOMPLETE, VerdictReason.DIFFERENCE)
    named = {(d.total_name, d.legal_entity, d.currency) for d in result.differences}
    assert named == {("credit", "IN01", "INR"), ("line_count", "IN01", None)}
    assert result.object == OBJ
    assert "110" not in repr(result)
    assert "110" not in str(result.to_canonical())


def test_missing_totals_are_unprovable() -> None:
    _, captured = balanced()
    result = verdict([], captured)
    assert (result.status, result.reason) == (Completeness.UNPROVABLE, VerdictReason.NO_TOTALS)


def test_partial_totals_never_give_complete() -> None:
    _, captured = balanced()
    result = verdict([count(2)], captured)
    assert (result.status, result.reason) == (Completeness.UNPROVABLE, VerdictReason.NO_SUMS)
    # A count that differs is a proven loss, not a lack of proof.
    assert verdict([count(3)], captured).status is Completeness.INCOMPLETE


def test_empty_object_is_complete() -> None:
    result = verdict([], (), records=0)
    assert (result.status, result.reason, result.grade) == (
        Completeness.COMPLETE,
        VerdictReason.EMPTY,
        None,
    )


def test_empty_object_of_a_source_that_states_nothing_is_unprovable() -> None:
    result = verdict([], (), records=0, offered=False)
    assert (result.status, result.reason) == (Completeness.UNPROVABLE, VerdictReason.NO_TOTALS)


def test_offsetting_errors_are_caught() -> None:
    # +100 on the debit side and -100 on the credit side net to zero: both must still differ.
    expected, _ = balanced()
    captured = captured_totals(rows([("IN01", "D", 210, 2), ("IN01", "C", 10, 2)]), CONTRACT)
    result = verdict(expected, captured)
    assert result.status is Completeness.INCOMPLETE
    assert {d.total_name for d in result.differences} == {"debit", "credit"}


def test_a_scope_the_source_does_not_state_is_a_difference() -> None:
    expected, _ = balanced()
    lines = [("IN01", "D", 110, 2), ("IN01", "C", 110, 2), ("IN02", "D", 1, 2)]
    result = verdict(expected, captured_totals(rows(lines), CONTRACT))
    assert result.status is Completeness.INCOMPLETE
    assert {d.legal_entity for d in result.differences} == {"IN02"}


def test_a_stated_zero_matches_nothing_captured() -> None:
    expected, captured = balanced()
    expected.append(stated("debit", 0, currency="KWD", scale=3))
    assert verdict(expected, captured).status is Completeness.COMPLETE


def test_rejected_record_prevents_complete() -> None:
    expected, captured = balanced()
    result = verdict(expected, captured, rejected=1)
    assert (result.status, result.reason) == (Completeness.INCOMPLETE, VerdictReason.REJECTED)


def test_quarantined_chunk_prevents_complete() -> None:
    expected, captured = balanced()
    result = verdict(expected, captured, quarantined=1, rejected=1)
    assert (result.status, result.reason) == (Completeness.INCOMPLETE, VerdictReason.QUARANTINED)


def test_records_without_any_captured_row_are_not_empty() -> None:
    # Every record rejected: no row reached the totals, but records were read.
    result = verdict([], (), records=1, rejected=1)
    assert result.status is Completeness.INCOMPLETE


def test_verdict_canonical_form_is_value_free() -> None:
    expected, _ = balanced()
    result = verdict(expected, ())
    assert result.to_canonical() == {
        "object": OBJ,
        "status": "INCOMPLETE",
        "reason": "DIFFERENCE",
        "grade": None,
        "differences": [
            {
                "total_name": d.total_name,
                "legal_entity": d.legal_entity,
                "ledger": d.ledger,
                "period": d.period,
                "currency": d.currency,
            }
            for d in result.differences
        ],
    }


def test_a_total_repr_shows_no_figure() -> None:
    total = Total("debit", "IN01", "GL", "2026-11", "INR", 987654321, 2)
    assert "987654321" not in repr(total)
    assert "987654321" not in str(total)


def test_judge_refuses_negative_counts() -> None:
    with pytest.raises(ValueError, match="records"):
        judge(OBJ, [], (), records=-1, rejected=0, quarantined=0, totals_offered=True)


# ---------------------------------------------------------------- the property

_ENTITIES = st.sampled_from(["IN01", "IN02"])
_CURRENCIES = st.sampled_from(["INR", "JPY"])
_NAMES = st.sampled_from(["debit", "credit", "line_count"])


@st.composite
def _figure(draw: st.DrawFn) -> tuple[str, str, str | None, int, int]:
    name = draw(_NAMES)
    currency = None if name == "line_count" else draw(_CURRENCIES)
    scale = 0 if name == "line_count" else draw(st.integers(0, 3))
    return name, draw(_ENTITIES), currency, draw(st.integers(0, 10**40)), scale


@st.composite
def totals(draw: st.DrawFn) -> tuple[list[ControlTotal], list[Total]]:
    """Expected and captured figures, often equal, often one small change apart."""
    expected = draw(st.lists(_figure(), max_size=6))
    captured = list(expected)
    change_one = draw(st.booleans())
    if change_one and captured:
        at = draw(st.integers(0, len(captured) - 1))
        name, entity, currency, unscaled, scale = captured[at]
        change = draw(st.sampled_from(["value", "drop", "scale_up", "entity"]))
        if change == "value":
            captured[at] = (
                name,
                entity,
                currency,
                unscaled + draw(st.sampled_from([-1, 1])),
                scale,
            )
        elif change == "drop":
            del captured[at]
        elif change == "scale_up" and name != "line_count":
            captured[at] = (name, entity, currency, unscaled * 10, scale + 1)  # same value
        else:
            captured[at] = (name, "IN03", currency, unscaled, scale)
    captured += draw(st.lists(_figure(), max_size=2))
    made = [
        stated(
            n, u, entity=e, currency=c, scale=s, grade=BALANCE if n != "line_count" else AGGREGATE
        )
        for n, e, c, u, s in expected
    ]
    return made, [Total(n, e, "GL", "2026-11", c, u, s) for n, e, c, u, s in captured]


def _value_by_key(
    figures: Sequence[ControlTotal | Total], family: set[str]
) -> dict[object, Fraction]:
    found: dict[object, Fraction] = {}
    for f in figures:
        if f.total_name in family:
            key = (f.total_name, f.legal_entity, f.currency)
            found[key] = found.get(key, Fraction(0)) + Fraction(f.unscaled, 10**f.scale)
    return {k: v for k, v in found.items() if v != 0}


@given(totals())
def test_judge_never_says_complete_on_any_difference(
    t: tuple[list[ControlTotal], list[Total]],
) -> None:
    expected, captured = t
    result = verdict(expected, captured, records=1)
    for family in ({"debit", "credit"}, {"line_count"}):
        stated = any(e.total_name in family for e in expected)
        if stated and _value_by_key(expected, family) != _value_by_key(captured, family):
            assert result.status is not Completeness.COMPLETE
            assert result.differences
    if result.status is Completeness.COMPLETE:
        assert any(e.total_name in {"debit", "credit"} for e in expected)
