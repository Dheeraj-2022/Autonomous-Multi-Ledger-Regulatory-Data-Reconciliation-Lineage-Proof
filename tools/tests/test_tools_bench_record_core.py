"""The record-core benchmark's own parts: its records, its arithmetic and its timed core.

The runs themselves need the Rust binary (``core``) or the L01 stack (``capture``); Task 12
ran them and ADR-0008 records what they printed.
"""

from __future__ import annotations

import io
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from ledgerproof.ingestion.contract.model import load_contract
from ledgerproof.ingestion.decode import worker
from ledgerproof.ingestion.decode.protocol import encode_request
from ledgerproof.ingestion.decode.reference import ReferenceRecordCore
from tools import bench_record_core as bench

SIM_GL = load_contract(bench.CONTRACT, bench.SCHEMA)
FAKE_DECODER = bench.ROOT / "services" / "ingestion" / "tests" / "ing_fake_decoder.py"


def test_synthetic_records_decode_and_one_in_97_is_rejected() -> None:
    [chunk] = bench.chunks(records=291, per_chunk=291)
    result = ReferenceRecordCore().decode(chunk, SIM_GL)
    assert len(result.spans) == 291
    assert [r.index for r in result.rejects] == [0, 97, 194]
    assert result.rows.num_rows == 288
    assert result.rows.column("description").null_count == 26  # 27 of n % 11 == 0, less rejected 0


def test_records_are_cut_like_the_pipeline_and_never_change() -> None:
    cut = bench.chunks(records=25, per_chunk=10)
    assert [chunk.count(b"SIM-LE-1") for chunk in cut] == [10, 10, 5]
    assert b"".join(cut) == b"".join(bench.synthetic_record(n) for n in range(25))
    assert bench.synthetic_record(5) == bench.synthetic_record(5)
    assert bench.PER_CHUNK == 10_000


def test_median_ratio_and_milliseconds_stay_exact() -> None:
    assert bench.median([5, 1, 9, 3, 7]) == 5
    with pytest.raises(ValueError, match="odd"):
        bench.median([1, 2])
    assert bench.ratio(10_000, 3_000) == Decimal("3.33")
    assert bench.ratio(1_500, 1_000) == Decimal("1.50")
    assert bench.ms(2_999_999) == 2


def test_children_run_like_the_parent_runs_them() -> None:
    assert bench.python_child()[:4] == [
        sys.executable,
        "-I",
        "-m",
        "ledgerproof.ingestion.decode.worker",
    ]
    assert bench.rust_child(Path("x"))[1:] == ["--max-rss-bytes", str(2 * 1024**3)]
    [request] = [encode_request(c, SIM_GL) for c in bench.chunks(records=3, per_chunk=3)]
    elapsed, reply = bench.child(bench.python_child(), request)
    expected = io.BytesIO()
    assert worker.run(bench.python_child()[4:], io.BytesIO(request), expected, lambda _: True) == 0
    assert reply == expected.getvalue()
    assert elapsed > 0


def test_bench_core_alternates_and_reports_medians() -> None:
    lines: list[str] = []
    child = bench.python_child()
    summary = bench.bench_core(child, child, SIM_GL, lines.append, records=300, runs=3)
    assert [line.split(" (")[1].split(")")[0] for line in lines[:3]] == [
        "python first",
        "rust first",
        "python first",
    ]
    assert lines[-1].startswith("rule 2, per core: rust child is ")
    assert (summary["records"], summary["chunks"], summary["runs"]) == (300, 1, 3)
    cores = summary["cores"]
    assert isinstance(cores, dict)
    assert set(cores) == {"python", "rust", "reference"}
    assert all(len(core["runs_ms"]) == 3 for core in cores.values())
    assert Decimal(str(summary["rule_2_speedup"])) > 0


def test_bench_core_stops_when_the_replies_differ(tmp_path: Path) -> None:
    junk = tmp_path / "reply"
    junk.write_bytes(b"\x00\x00\x00\x00")
    other = [sys.executable, "-I", str(FAKE_DECODER), "reply", str(junk)]
    with pytest.raises(SystemExit, match="run 1: the two cores' replies differ"):
        bench.bench_core(bench.python_child(), other, SIM_GL, print, records=3, runs=1)


def test_the_timed_core_counts_and_passes_through() -> None:
    timed = bench.Timed(ReferenceRecordCore())
    # A whole pipeline chunk: Windows' monotonic clock moves in steps of about 15.6 ms.
    [chunk] = bench.chunks(records=bench.PER_CHUNK)
    result = timed.decode(chunk, SIM_GL)
    assert result == ReferenceRecordCore().decode(chunk, SIM_GL)
    entries = timed.commit(chunk, result.spans, b"k" * 32, 0, SIM_GL.fingerprint)
    assert len(entries) == bench.PER_CHUNK
    assert timed.decode_ns > 0
    assert timed.commit_ns > 0


def test_machine_names_the_hardware() -> None:
    assert set(bench.machine()) == {"processor", "system", "logical_cpus", "python"}
