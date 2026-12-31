"""Task 12's benchmark: the Python record core against the Rust candidate (ADR-0008).

``core``: the same 100,000 synthetic SIM-GL records, cut into the pipeline's 10,000-record
chunks, decoded by each decoder child in turn (one process at a time, so one core), five runs
alternating which goes first. A child's time runs from its spawn to its exit, its whole reply
read: what the parent pays per chunk. Both replies must be identical, byte for byte. The
in-process reference is timed too, for comparison. About a minute.

``capture``: whole 20,000-line captures against the L01 stack (the gate's database and bucket,
each run under a tenant of its own), timing decode and commit inside them: five sets of one
capture per core, the order rotating, judged on the medians.

Rules 2 and 3 of ADR-0008 compare the children: the Rust binary replaces ``decode/worker.py``,
the sandboxed child, and ``commit`` stays in the parent either way. Times are integer
nanoseconds; ratios are ``Decimal``. Nothing here reads or prints a record.

Usage: ``python -m tools.bench_record_core {core|capture} --exe PATH [--out FILE]``

Task 12's Rust candidate failed rule 3 and was deleted (ADR-0008). To rerun the comparison,
restore ``services/ingestion/record-core`` from commit ``55618de`` and build it with its
``check.sh`` in the pinned container; ``--exe`` also takes any other child that speaks the
protocol.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Final

from ledgerproof.ingestion.capture import pipeline
from ledgerproof.ingestion.capture.pipeline import Capture, RunSpec
from ledgerproof.ingestion.contract.model import SourceContract, load_contract
from ledgerproof.ingestion.decode.client import ProcessRecordCore
from ledgerproof.ingestion.decode.frames import RecordSpan, encode_frame
from ledgerproof.ingestion.decode.protocol import DecodeResult, RecordCore, encode_request
from ledgerproof.ingestion.decode.reference import ReferenceRecordCore
from ledgerproof.ingestion.store.metadata import RunKey
from ledgerproof.ingestion.types import LegalEntity
from tools.gates.l01 import SLICE_LINES
from tools.gates.l01_drive import CLOCK, _load, _Stack, _stack, _uuid7

ROOT: Final = Path(__file__).resolve().parents[1]
CONTRACT: Final = ROOT / "config" / "sources" / "sim_gl.v1.yaml"
SCHEMA: Final = ROOT / "config" / "schemas" / "source-contract.v1.schema.json"
RECORDS: Final = 100_000
PER_CHUNK: Final = 10_000  # CaptureSettings.max_records_per_chunk's default
RUNS: Final = 5
LIMIT: Final = 2 * 1024**3
_MS: Final = 1_000_000
_CENT: Final = Decimal("0.01")

_ACCOUNTS: Final = (b"1000", b"1100", b"2000", b"4000", b"5000", b"6100", b"7200")
_CURRENCIES: Final = (b"INR", b"INR", b"INR", b"USD", b"JPY", b"KWD")
_WORDS: Final = (b"settlement", b"fee", b"gst on fee", b"refund", b"chargeback", b"accrual")


def synthetic_record(n: int) -> bytes:
    """Record ``n``: varied but fixed, and one in 97 with an amount that is rejected."""
    amount = f"{'-' if n % 2 else ''}{(n * 7919) % 10_000_000}.{n % 100:02d}".encode()
    columns = [
        f"E-{n // 3:07d}".encode(),
        str(n % 3 + 1).encode(),
        b"SIM-LE-1",
        b"SIM-GL",
        b"2026-11",
        _ACCOUNTS[n % len(_ACCOUNTS)],
        _CURRENCIES[n % len(_CURRENCIES)],
        b"D" if n % 2 else b"C",
        b"1,5" if n % 97 == 0 else amount,
        f"2026-11-{n % 30 + 1:02d}".encode(),
        None if n % 11 == 0 else _WORDS[n % len(_WORDS)] * (n % 4 + 1),
    ]
    return encode_frame(columns)


def chunks(records: int = RECORDS, per_chunk: int = PER_CHUNK) -> list[bytes]:
    return [
        b"".join(synthetic_record(n) for n in range(start, min(start + per_chunk, records)))
        for start in range(0, records, per_chunk)
    ]


def child(argv: Sequence[str], request: bytes) -> tuple[int, bytes]:
    """One decoder child, as the parent runs it: empty environment, the request on stdin."""
    started = time.monotonic_ns()
    done = subprocess.run(
        list(argv), input=request, capture_output=True, env={}, timeout=300, check=True
    )
    return time.monotonic_ns() - started, done.stdout


def python_child() -> list[str]:
    return [sys.executable, "-I", "-m", "ledgerproof.ingestion.decode.worker", *_limit()]


def rust_child(exe: Path) -> list[str]:
    return [str(exe), *_limit()]


def _limit() -> list[str]:
    return ["--max-rss-bytes", str(LIMIT)]


def median(values: Sequence[int]) -> int:
    """Of an odd number of values: the middle one, an integer."""
    if len(values) % 2 == 0:
        raise ValueError("an odd number of values has a middle one")
    return sorted(values)[len(values) // 2]


def ratio(slow: int, fast: int) -> Decimal:
    return (Decimal(slow) / Decimal(fast)).quantize(_CENT)


def ms(ns: int) -> int:
    return ns // _MS


def bench_core(
    python: Sequence[str],
    rust: Sequence[str],
    contract: SourceContract,
    out: Callable[[str], None],
    *,
    records: int = RECORDS,
    runs: int = RUNS,
) -> dict[str, object]:
    """``python`` and ``rust`` are the two children's command lines."""
    cut = chunks(records)
    requests = [encode_request(chunk, contract) for chunk in cut]
    argvs = {"python": python, "rust": rust}
    times: dict[str, list[int]] = {"python": [], "rust": [], "reference": []}
    for run in range(runs):
        order = ("python", "rust") if run % 2 == 0 else ("rust", "python")
        replies: dict[str, list[bytes]] = {}
        for name in order:
            total, replies[name] = 0, []
            for request in requests:
                elapsed, reply = child(argvs[name], request)
                total += elapsed
                replies[name].append(reply)
            times[name].append(total)
        if replies["python"] != replies["rust"]:
            raise SystemExit(f"run {run + 1}: the two cores' replies differ")
        started = time.monotonic_ns()
        for chunk in cut:
            ReferenceRecordCore().decode(chunk, contract)
        times["reference"].append(time.monotonic_ns() - started)
        out(
            f"run {run + 1}/{runs} ({order[0]} first): python {ms(times['python'][-1])} ms, "
            f"rust {ms(times['rust'][-1])} ms, in-process reference "
            f"{ms(times['reference'][-1])} ms; replies identical"
        )
    summary = {
        name: {
            "median_ms": ms(median(t)),
            "spread_ms": ms(max(t) - min(t)),
            "runs_ms": [ms(v) for v in t],
        }
        for name, t in times.items()
    }
    speedup = ratio(median(times["python"]), median(times["rust"]))
    out(
        f"median of {runs}: python child {summary['python']['median_ms']} ms "
        f"(spread {summary['python']['spread_ms']}), rust child {summary['rust']['median_ms']} ms "
        f"(spread {summary['rust']['spread_ms']}), in-process reference "
        f"{summary['reference']['median_ms']} ms (spread {summary['reference']['spread_ms']})"
    )
    out(f"rule 2, per core: rust child is {speedup}x the python child (needs >= 5)")
    return {
        "records": records,
        "chunks": len(requests),
        "request_bytes": sum(len(r) for r in requests),
        "runs": runs,
        "cores": summary,
        "rule_2_speedup": str(speedup),
        "rule_2_reference_speedup": str(ratio(median(times["reference"]), median(times["rust"]))),
    }


class Timed:
    """A record core that counts the time spent inside it."""

    def __init__(self, core: RecordCore) -> None:
        self.core = core
        self.decode_ns = 0
        self.commit_ns = 0

    def decode(self, chunk: bytes, contract: SourceContract) -> DecodeResult:
        started = time.monotonic_ns()
        try:
            return self.core.decode(chunk, contract)
        finally:
            self.decode_ns += time.monotonic_ns() - started

    def commit(
        self, chunk: bytes, spans: Sequence[RecordSpan], k_batch: bytes, start: int, schema: str
    ) -> list[bytes]:
        started = time.monotonic_ns()
        try:
            return self.core.commit(chunk, spans, k_batch, start, schema)
        finally:
            self.commit_ns += time.monotonic_ns() - started


def bench_capture(
    exe: Path, out: Callable[[str], None], runs: int = RUNS
) -> dict[str, object]:  # pragma: no cover
    """Only the L01 stack can run this. ``runs`` sets of one capture per core, the order rotating.

    One capture per core is what the plan asks for, but the work outside the core (source
    reads, storage, Postgres) varies by seconds between captures, so rule 3 is judged on the
    medians of ``runs`` sets.
    """
    _load(SLICE_LINES)
    stack = _stack()
    cores: dict[str, Callable[[], RecordCore]] = {
        "python child": ProcessRecordCore,
        "rust child": lambda: ProcessRecordCore(argv=rust_child(exe)),
        "in-process reference": ReferenceRecordCore,
    }
    names = list(cores)
    found: dict[str, list[dict[str, object]]] = {name: [] for name in names}
    walls: dict[str, list[int]] = {name: [] for name in names}
    for index in range(runs):
        order = names[index % len(names) :] + names[: index % len(names)]
        for name in order:
            verdict, wall, timed = _one_capture(stack, cores[name]())
            walls[name].append(wall)
            found[name].append(
                {
                    "verdict": verdict,
                    "wall_ms": ms(wall),
                    "decode_ms": ms(timed.decode_ns),
                    "commit_ms": ms(timed.commit_ns),
                }
            )
            out(
                f"set {index + 1} {name}: {verdict}, wall {ms(wall)} ms, "
                f"decode {ms(timed.decode_ns)} ms, commit {ms(timed.commit_ns)} ms"
            )
    medians = {name: median(walls[name]) for name in names}
    speedup = ratio(medians["python child"], medians["rust child"])
    out(
        "median wall of "
        + ", ".join(f"{name} {ms(medians[name])} ms" for name in names)
        + f"; spread {', '.join(f'{ms(max(w) - min(w))} ms' for w in walls.values())}"
    )
    out(f"rule 3, whole capture: {speedup}x the python child's median capture (needs >= 1.5)")
    return {
        "lines": SLICE_LINES,
        "runs": runs,
        "captures": found,
        "median_wall_ms": {name: ms(value) for name, value in medians.items()},
        "rule_3_speedup": str(speedup),
    }


def _one_capture(stack: _Stack, core: RecordCore) -> tuple[str, int, Timed]:  # pragma: no cover
    """One whole capture under a fresh tenant: its verdict, its wall time and its timed core."""
    timed = Timed(core)
    base = stack.capture(f"t-bench-{_uuid7().hex}")
    capture = Capture(
        store=base.store, objects=base.objects, kms=base.kms,
        source_id=base.source_id, source=base.source, core=timed,
        contracts=base.contracts, settings=base.settings, clock=base.clock,
    )  # fmt: skip
    spec = RunSpec(
        run=RunKey(legal_entity=LegalEntity("SIM-ENT-A"), run_id=f"run-{_uuid7().hex}"),
        source_id="sim_gl", ledger="SIM-GL", period="2026-01", close_epoch=1,
        valid_from=datetime(2026, 1, 31, 18, 30, tzinfo=UTC),
    )  # fmt: skip
    run = pipeline.open_run(capture, spec)
    started = time.monotonic_ns()
    verdict = pipeline.capture_run(capture, run, deadline=CLOCK.now() + timedelta(minutes=10))
    return verdict.value, time.monotonic_ns() - started, timed


def machine() -> dict[str, object]:
    return {
        "processor": platform.processor(),
        "system": f"{platform.system()} {platform.release()} {platform.version()}",
        "logical_cpus": os.cpu_count(),
        "python": platform.python_version(),
    }


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover
    parser = argparse.ArgumentParser(prog="python -m tools.bench_record_core")
    parser.add_argument("mode", choices=("core", "capture"))
    parser.add_argument("--exe", type=Path, required=True, help="the lpi-record-core binary")
    parser.add_argument("--out", type=Path, help="also write the summary here, as JSON")
    args = parser.parse_args(argv)
    if not args.exe.is_file():
        parser.error(f"{args.exe.name} is not built")

    def out(line: str) -> None:
        print(line, flush=True)

    out(f"machine: {json.dumps(machine())}")
    if args.mode == "core":
        contract = load_contract(CONTRACT, SCHEMA)
        summary = bench_core(python_child(), rust_child(args.exe), contract, out)
    else:
        summary = bench_capture(args.exe, out)
    summary = {"mode": args.mode, "machine": machine(), **summary}
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
