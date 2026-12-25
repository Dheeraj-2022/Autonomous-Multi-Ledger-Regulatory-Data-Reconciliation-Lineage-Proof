"""The bank-ledger simulator and ``lpi-sim`` (L01 Task 7).

The simulator is what later captures are proved against, so its own invariants (balanced,
exact, deterministic, faults that change only what they name) are checked here.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.testing.bank_simulator.cli import main
from ledgerproof.testing.bank_simulator.faults import Fault
from ledgerproof.testing.bank_simulator.generate import balances_of, simulate
from ledgerproof.testing.bank_simulator.model import (
    PeriodBalance,
    PeriodStatus,
    SimAmount,
    SimLedger,
    SimLine,
)

ROOT = Path(__file__).resolve().parents[3]
SEED = 7
LINES = 600
NONE: frozenset[Fault] = frozenset()
MINOR_UNITS = {"JPY": 0, "INR": 2, "USD": 2, "KWD": 3}
BIG_ACCOUNTS = {"SIM-ACC-BIG-D", "SIM-ACC-BIG-C"}
LIMIT = 10**38


@pytest.fixture(scope="module")
def clean() -> SimLedger:
    return simulate(SEED, LINES, NONE)


def faulted(*faults: Fault) -> SimLedger:
    return simulate(SEED, LINES, frozenset(faults))


def keys(lines: tuple[SimLine, ...]) -> list[tuple[str | None, int]]:
    return [(line.entry_id, line.line_no) for line in lines]


def one_missing(shorter: tuple[SimLine, ...], longer: tuple[SimLine, ...]) -> int:
    """The index in ``longer`` of the only line that ``shorter`` lacks."""
    assert len(longer) == len(shorter) + 1
    index = next((i for i, line in enumerate(shorter) if line != longer[i]), len(shorter))
    assert longer[:index] + longer[index + 1 :] == shorter
    return index


# ------------------------------------------------------------------------------ shape


def test_line_fields_mirror_the_source_contract() -> None:
    path = ROOT / "config" / "sources" / "sim_gl.v1.yaml"
    contract = yaml.safe_load(path.read_text(encoding="utf-8"))

    assert list(SimLine.model_fields) == [field["name"] for field in contract["fields"]]


def test_models_are_frozen_strict_and_closed(clean: SimLedger) -> None:
    line = clean.lines[0]

    with pytest.raises(ValidationError):
        line.account = "SIM-ACC-9999"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        SimLine.model_validate({**dict(line), "extra": "SIM"})
    with pytest.raises(ValidationError):
        SimLine.model_validate({**dict(line), "line_no": "1"})
    with pytest.raises(ValidationError):
        SimAmount(unscaled=0, scale=2)
    with pytest.raises(ValidationError):
        SimAmount(unscaled=LIMIT, scale=2)


def test_a_null_entry_id_is_refused_outside_the_fault_path(clean: SimLedger) -> None:
    with pytest.raises(ValidationError, match="NULL_KEY"):
        SimLine.model_validate({**dict(clean.lines[0]), "entry_id": None})


@pytest.mark.parametrize("lines", [4, 5, 6, 7, 101, LINES])
def test_holds_exactly_the_requested_number_of_lines(lines: int) -> None:
    ledger = simulate(SEED, lines, NONE)

    assert len(ledger.lines) == lines
    assert len(set(keys(ledger.lines))) == lines


@pytest.mark.parametrize("lines", [1, 2, 3])
def test_a_tiny_request_gives_the_smallest_ledger(lines: int) -> None:
    assert len(simulate(SEED, lines, NONE).lines) == 4


@pytest.mark.parametrize("lines", [-1, 0, 100_001])
def test_refuses_a_line_count_outside_the_limits(lines: int) -> None:
    with pytest.raises(ValueError, match="lines"):
        simulate(SEED, lines, NONE)


def test_rows_are_in_a_fixed_order(clean: SimLedger) -> None:
    assert list(clean.lines) == sorted(
        clean.lines,
        key=lambda x: (x.legal_entity, x.ledger, x.period, str(x.entry_id), x.line_no),
    )
    assert list(clean.balances) == sorted(
        clean.balances,
        key=lambda x: (x.legal_entity, x.ledger, x.period, x.account, x.currency),
    )
    assert list(clean.statuses) == sorted(
        clean.statuses, key=lambda x: (x.legal_entity, x.ledger, x.period)
    )


def test_every_period_with_lines_has_one_status(clean: SimLedger) -> None:
    scopes = [(s.legal_entity, s.ledger, s.period) for s in clean.statuses]

    assert len(scopes) == len(set(scopes))
    assert set(scopes) == {(x.legal_entity, x.ledger, x.period) for x in clean.lines}
    assert {s.status for s in clean.statuses} == {"OPEN", "CLOSED"}
    assert all((s.close_epoch > 0) == (s.status == "CLOSED") for s in clean.statuses)


def test_posting_date_falls_inside_its_period(clean: SimLedger) -> None:
    assert all(line.posting_date.isoformat()[:7] == line.period for line in clean.lines)


def test_text_cases_are_present_even_in_a_small_ledger() -> None:
    descriptions = [line.description for line in simulate(SEED, 8, NONE).lines]

    assert None in descriptions
    assert any(d is not None and d.endswith(" ") for d in descriptions)
    assert any(d is not None and "\n" in d.strip() for d in descriptions)


# ------------------------------------------------------------------------ determinism


def test_same_seed_same_bytes(clean: SimLedger) -> None:
    again = simulate(SEED, LINES, NONE)

    assert again.to_bytes() == clean.to_bytes()
    assert simulate(SEED + 1, LINES, NONE).to_bytes() != clean.to_bytes()
    assert faulted(*Fault).to_bytes() == faulted(*Fault).to_bytes()


def test_bytes_are_canonical_with_large_integers_as_strings(clean: SimLedger) -> None:
    line = clean.lines[0]
    row = clean.balances[0]

    assert line.model_dump()["amount"]["unscaled"] == str(line.amount.unscaled)
    assert row.model_dump()["debit_total"] == str(row.debit_total)
    assert row.model_dump()["credit_total"] == str(row.credit_total)
    assert clean.to_bytes() == canonical_bytes(clean.model_dump())


# ------------------------------------------------------------------------------ money


def test_debits_equal_credits_per_entity_and_currency(clean: SimLedger) -> None:
    net: defaultdict[tuple[str, str, str, str], int] = defaultdict(int)
    entries: defaultdict[tuple[str | None, str], int] = defaultdict(int)
    for line in clean.lines:
        signed = line.amount.unscaled if line.side == "D" else -line.amount.unscaled
        net[(line.legal_entity, line.ledger, line.period, line.currency)] += signed
        entries[(line.entry_id, line.currency)] += signed

    assert set(net.values()) == {0}
    assert set(entries.values()) == {0}


def test_balances_equal_the_sum_of_lines(clean: SimLedger) -> None:
    sums: defaultdict[tuple[str, str, str, str, str, int], list[int]] = defaultdict(lambda: [0, 0])
    for x in clean.lines:
        key = (x.legal_entity, x.ledger, x.period, x.account, x.currency, x.amount.scale)
        sums[key][x.side == "C"] += x.amount.unscaled

    assert {
        (b.legal_entity, b.ledger, b.period, b.account, b.currency, b.scale): [
            b.debit_total,
            b.credit_total,
        ]
        for b in clean.balances
    } == dict(sums)
    assert len(clean.balances) == len(sums)


def test_covers_zero_two_and_three_decimal_currencies(clean: SimLedger) -> None:
    assert {line.currency for line in clean.lines} == set(MINOR_UNITS)
    assert all(line.amount.scale == MINOR_UNITS[line.currency] for line in clean.lines)
    assert {line.currency for line in simulate(SEED, 8, NONE).lines} == set(MINOR_UNITS)


def test_includes_a_38_digit_amount(clean: SimLedger) -> None:
    big = [line for line in clean.lines if line.amount.unscaled >= 10**37]

    assert sorted(line.account for line in big) == sorted(BIG_ACCOUNTS)
    assert {line.side for line in big} == {"D", "C"}
    assert len({line.entry_id for line in big}) == 1
    assert {(line.currency, line.amount.scale) for line in big} == {("INR", 2)}
    assert all(len(str(line.amount.unscaled)) == 38 for line in big)
    assert big == [line for line in clean.lines if line.account in BIG_ACCOUNTS]
    assert all(b.debit_total < LIMIT and b.credit_total < LIMIT for b in clean.balances)


@pytest.mark.parametrize("side", ["D", "C"])
def test_refuses_a_total_that_would_reach_39_digits(clean: SimLedger, side: str) -> None:
    line = SimLine.model_validate(
        {**dict(clean.lines[0]), "side": side, "amount": SimAmount(unscaled=LIMIT - 1, scale=2)}
    )
    one = SimLine.model_validate({**dict(line), "amount": SimAmount(unscaled=1, scale=2)})

    assert len(balances_of((line,))) == 1
    with pytest.raises(ValueError, match="38 digits"):
        balances_of((line, one))


# ----------------------------------------------------------------------------- faults


def test_drop_row_removes_one_line(clean: SimLedger) -> None:
    ledger = faulted(Fault.DROP_ROW)

    one_missing(ledger.lines, clean.lines)
    assert ledger.balances == clean.balances
    assert ledger.statuses == clean.statuses


def test_wrong_total_adds_one_to_one_debit_total(clean: SimLedger) -> None:
    ledger = faulted(Fault.WRONG_TOTAL)

    pairs = zip(clean.balances, ledger.balances, strict=True)
    changed = [(a, b) for a, b in pairs if a != b]
    assert len(changed) == 1
    before, after = changed[0]
    assert dict(after) == {**dict(before), "debit_total": before.debit_total + 1}
    assert ledger.lines == clean.lines
    assert ledger.statuses == clean.statuses


def test_no_totals_empties_the_balances(clean: SimLedger) -> None:
    ledger = faulted(Fault.NO_TOTALS)

    assert ledger.balances == ()
    assert ledger.lines == clean.lines
    assert ledger.statuses == clean.statuses


def test_duplicate_key_adds_one_line_with_a_used_key(clean: SimLedger) -> None:
    ledger = faulted(Fault.DUPLICATE_KEY)

    index = one_missing(clean.lines, ledger.lines)
    extra, original = ledger.lines[index], ledger.lines[index - 1]
    assert keys((extra,)) == keys((original,))
    assert (extra.legal_entity, extra.ledger, extra.period) == (
        original.legal_entity,
        original.ledger,
        original.period,
    )
    # Every other field comes from a different, ordinary line of the clean ledger.
    others = {**dict(extra), "entry_id": None, "line_no": 0}
    donors = [x for x in clean.lines if {**dict(x), "entry_id": None, "line_no": 0} == others]
    assert donors
    assert keys((original,))[0] not in keys(tuple(donors))
    assert extra.account not in BIG_ACCOUNTS
    assert ledger.balances == clean.balances
    assert ledger.statuses == clean.statuses


def test_null_key_nulls_one_entry_id(clean: SimLedger) -> None:
    ledger = faulted(Fault.NULL_KEY)

    pairs = zip(clean.lines, ledger.lines, strict=True)
    changed = [(a, b) for a, b in pairs if a != b]
    assert len(changed) == 1
    before, after = changed[0]
    assert dict(after) == {**dict(before), "entry_id": None}
    assert ledger.balances == clean.balances
    assert ledger.statuses == clean.statuses


def test_empty_period_adds_one_closed_status_after_every_period(clean: SimLedger) -> None:
    ledger = faulted(Fault.EMPTY_PERIOD)

    added = [s for s in ledger.statuses if s not in clean.statuses]
    assert len(added) == 1
    empty = added[0]
    assert tuple(s for s in ledger.statuses if s != empty) == clean.statuses
    assert empty.status == "CLOSED"
    assert empty.close_epoch > 0
    assert all(empty.period > s.period for s in clean.statuses)
    assert (empty.legal_entity, empty.ledger) in {
        (s.legal_entity, s.ledger) for s in clean.statuses
    }
    assert ledger.lines == clean.lines
    assert ledger.balances == clean.balances


@pytest.mark.parametrize("lines", [4, LINES])
def test_each_fault_changes_only_what_it_names(lines: int) -> None:
    """All faults together equal the single faults combined: none moves another's target."""
    base = simulate(SEED, lines, NONE)
    single = {fault: simulate(SEED, lines, frozenset({fault})) for fault in Fault}
    together = simulate(SEED, lines, frozenset(Fault))

    dropped = base.lines[one_missing(single[Fault.DROP_ROW].lines, base.lines)]
    nulled = next(
        a for a, b in zip(base.lines, single[Fault.NULL_KEY].lines, strict=True) if a != b
    )
    doubled = single[Fault.DUPLICATE_KEY].lines
    at = one_missing(base.lines, doubled)
    extra, copied = doubled[at], doubled[at - 1]
    assert len({*keys((dropped, nulled, copied))}) == 3

    expected: list[SimLine] = []
    for line in base.lines:
        if line == dropped:
            continue
        expected.append(
            next(x for x in single[Fault.NULL_KEY].lines if x.entry_id is None)
            if line == nulled
            else line
        )
        if line == copied:
            expected.append(extra)
    assert together.lines == tuple(expected)
    assert together.statuses == single[Fault.EMPTY_PERIOD].statuses
    # NO_TOTALS leaves no row for WRONG_TOTAL to show in.
    assert together.balances == ()
    both = simulate(SEED, lines, frozenset({Fault.WRONG_TOTAL, Fault.DROP_ROW}))
    assert both.balances == single[Fault.WRONG_TOTAL].balances
    assert both.lines == single[Fault.DROP_ROW].lines


# ------------------------------------------------------------------------ identifiers


@pytest.mark.parametrize("faults", [NONE, frozenset(Fault)])
def test_no_real_identifiers(faults: frozenset[Fault]) -> None:
    ledger = simulate(SEED, LINES, faults)
    names = {"entry_id", "legal_entity", "ledger", "account", "description"}
    codes = {
        "currency": re.compile("JPY|INR|USD|KWD"),
        "side": re.compile("D|C"),
        "period": re.compile(r"2026-\d{2}"),
        "status": re.compile("OPEN|CLOSED"),
    }
    rows: list[SimLine | PeriodBalance | PeriodStatus] = [
        *ledger.lines,
        *ledger.balances,
        *ledger.statuses,
    ]

    for row in rows:
        for field, value in dict(row).items():
            if not isinstance(value, str):
                continue
            if field in names:
                assert value.startswith("SIM"), field
            else:
                assert codes[field].fullmatch(value), field


# ---------------------------------------------------------------------------- lpi-sim


def test_cli_writes_the_ledger_and_prints_only_hash_and_count(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "ledger.json"
    args = ["--seed", "7", "--lines", "50", "--fault", "DROP_ROW", "--fault", "EMPTY_PERIOD"]

    assert main([*args, "--out", str(out)]) == 0

    wanted = simulate(7, 50, frozenset({Fault.DROP_ROW, Fault.EMPTY_PERIOD})).to_bytes()
    assert out.read_bytes() == wanted
    printed = capsys.readouterr()
    assert printed.out == f"sha256 {hashlib.sha256(wanted).hexdigest()}\nlines 49\n"
    assert printed.err == ""


def test_cli_refuses_to_overwrite(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "ledger.json"
    out.write_bytes(b"keep me")

    assert main(["--seed", "7", "--lines", "50", "--out", str(out)]) == 2
    assert out.read_bytes() == b"keep me"
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "args",
    [
        ["--seed", "7", "--lines", "0"],
        ["--seed", "-1", "--lines", "10"],
        ["--seed", "7", "--lines", "100001"],
    ],
)
def test_cli_reports_bad_values_as_usage_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], args: list[str]
) -> None:
    out = tmp_path / "ledger.json"

    assert main([*args, "--out", str(out)]) == 2
    assert not out.exists()
    assert "lpi-sim" in capsys.readouterr().err


def test_cli_rejects_an_unknown_fault(tmp_path: Path) -> None:
    out = tmp_path / "ledger.json"

    with pytest.raises(SystemExit) as stop:
        main(["--seed", "7", "--lines", "10", "--fault", "NOPE", "--out", str(out)])

    assert stop.value.code == 2
    assert not out.exists()
