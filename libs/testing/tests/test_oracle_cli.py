"""``lp-oracle``: exit codes, the printed counts, and output lines that parse back."""

from __future__ import annotations

import json
import sys
import time
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.core.taxonomy import BreakSubtype
from ledgerproof.testing.oracle import run_oracle
from ledgerproof.testing.oracle.cli import main
from libs.testing.tests.oracle_dataset import World, clean_world


def broken_world() -> World:
    """A missing GL leg, a netted refund and a lagged batch on a stale snapshot."""
    world = World()
    world.sale("SB00000001", "10000.00", journals=0)
    world.settle("SB00000001")
    sale = world.sale("SB00000002", "5000.00", merchant="MID0002")
    world.refund(sale, "400.00")
    world.settle("SB00000002", short="400.00")
    world.sale("SB00000003", "200.00", currency="USD")
    world.settle("SB00000003", lag=2, stale=3)
    return world


def test_clean_dataset_exits_0_and_counts_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = clean_world().write(tmp_path / "data")
    assert main(["run", "--dataset", str(root)]) == 0
    captured = capsys.readouterr()
    counts = dict(line.split() for line in captured.out.splitlines())
    assert counts == {**{subtype.value: "0" for subtype in BreakSubtype}, "total": "0"}
    assert captured.err == ""


def test_breaks_are_counted_and_written(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = broken_world().write(tmp_path / "data")
    out = tmp_path / "breaks.jsonl"
    assert main(["run", "--dataset", str(root), "--out", str(out)]) == 0
    counts = dict(line.split() for line in capsys.readouterr().out.splitlines())
    assert {name: n for name, n in counts.items() if n != "0"} == {
        "settlement_lag_T+2": "1",
        "missing_gl_leg": "1",
        "partial_refund_netted": "1",
        "total": "3",
    }

    raw = out.read_bytes()
    lines = raw.splitlines(keepends=True)
    parsed = [json.loads(line, parse_float=Decimal) for line in lines]
    assert raw == b"".join(canonical_bytes(item) + b"\n" for item in parsed), "canonical lines"
    assert [item["break_key"] for item in parsed] == [b.break_key for b in run_oracle(root)]
    assert parsed[0] == {
        "break_key": "BATCH:SB00000002",
        "key_kind": "BATCH",
        "category": "AMOUNT_MISMATCH",
        "subtype": "partial_refund_netted",
        "batch_id": "SB00000002",
        "valid_date": "2026-01-06",
        "gateway_txn_ids": ["GTX0000000002", "GTX0000000003"],
        "bank_line_refs": ["BRB00000000002"],
        "gl_line_refs": [f"JE0000000004:{n}" for n in range(1, 6)],
        "delta_amount": "-400",
        "delta_currency": "INR",
        "delta_days": None,
        "fx_snapshot_id": None,
        "contributing_findings": [
            {
                "check_id": "C5",
                "category": "AMOUNT_MISMATCH",
                "subtype": "partial_refund_netted",
                "delta_amount": "-400",
                "delta_currency": "INR",
                "delta_days": None,
                "fx_snapshot_id": None,
            }
        ],
    }
    assert [f["check_id"] for f in parsed[1]["contributing_findings"]] == ["C3", "D3"]


def test_contract_violation_exits_2_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = clean_world().write(tmp_path / "data")
    (root / "reference" / "merchants.csv").unlink()
    out = tmp_path / "breaks.jsonl"
    assert main(["run", "--dataset", str(root), "--out", str(out)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "reference/merchants.csv: file: is missing" in captured.err
    assert not out.exists()


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["run"],
        ["walk"],
        ["run", "--dataset", "{root}", "--bogus"],
        ["run", "--dataset", "{root}/no-such-directory"],
        ["run", "--dataset", "{root}", "--out", "{root}/no-such-directory/breaks.jsonl"],
        ["run", "--dataset", "{root}", "--out", "{root}"],
    ],
)
def test_usage_errors_exit_64(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    root = clean_world().write(tmp_path)
    with pytest.raises(SystemExit) as caught:
        main([argument.replace("{root}", str(root)) for argument in arguments])
    assert caught.value.code == 64
    assert "usage: lp-oracle" in capsys.readouterr().err


@pytest.mark.slow
def test_100k_rows_take_well_under_a_minute(tmp_path: Path) -> None:
    """1000 batches of 100 sales, with one lagged batch in every fifty."""
    world = World()
    for number in range(1000):
        batch_id = f"SB{number:08d}"
        merchant = ("MID0001", "MID0002")[number % 2]
        currency = ("INR", "USD", "EUR", "AED")[number % 4]
        day = date(2026, 1, 1) + timedelta(days=number % 30)
        for row in range(100):
            world.sale(batch_id, f"{row + 1}99.95", merchant=merchant, currency=currency, day=day)
        world.settle(batch_id, lag=int(number % 50 == 0))
    root = world.write(tmp_path)
    started = time.perf_counter()
    breaks = run_oracle(root)
    elapsed = time.perf_counter() - started
    sys.stdout.write(f"run_oracle: 100000 rows in {elapsed:.1f} s\n")
    assert len(breaks) == 20
    assert elapsed < 30
