"""``python -m tools.scale run``: the L00 scale proof for one row count (plan sections 2 and 6).

Steps, each measured in its own child process (``tools.scale.child``):

1. ``baseline``     (``--baseline-rows M``) generate M rows, for the linear-time check
2. ``generate``     generate N rows, seed 42, ``--evidence none`` (plan D4)
3. ``verify``       (``--verify``) ``lp-verify`` on that dataset: recall 100 %, 0/0/0
4. ``determinism``  (``--determinism``) generate N rows again; tree hashes must be equal

Each dataset is deleted after its last use (``--keep`` keeps them), so a 10M run fits a
CI runner's disk. The verdict and the report come from ``tools.scale.core``. Exit codes:
0 PASS, 1 FAIL, 2 refused before anything ran (non-empty out dir, too little disk).

Heavy runs belong on CI (``.github/workflows/scale.yml``), not on a laptop.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

from tools.gates.l00 import Check, Outcome, check_determinism, check_verify
from tools.scale import child
from tools.scale.core import (
    Budgets,
    RunnerInfo,
    Step,
    StepName,
    build_report,
    evaluate,
    preflight,
)

ROOT: Final = Path(__file__).resolve().parents[2]
SEED: Final = "42"
DEFAULT_CONFIG: Final = "config/generator/default.v1.yaml"
_NS_PER_MS: Final = 1_000_000
EXIT_REFUSED: Final = 2


@dataclass(frozen=True, slots=True)
class Raw:
    """What one measured command did. ``peak_rss_bytes`` is None if the child left no record
    (for example, killed by the OOM killer)."""

    exit_code: int
    output: str
    elapsed_ms: int
    peak_rss_bytes: int | None


@dataclass(frozen=True, slots=True)
class Options:
    rows: int
    out: Path
    report: Path
    verify: bool
    determinism: bool
    baseline_rows: int | None
    config: Path | None
    force: bool
    keep: bool


class Ops(Protocol):
    def measure(self, name: StepName, argv: list[str]) -> Raw: ...
    def tree_hash(self, path: Path) -> str: ...
    def remove(self, path: Path) -> None: ...
    def runner(self, out: Path) -> RunnerInfo: ...
    def head(self) -> str: ...


def generate_argv(rows: int, out: Path, config: Path | None) -> list[str]:
    argv = ["lp-chaos", "generate", "--seed", SEED, "--rows", str(rows), "--evidence", "none"]
    argv += ["--out", str(out)]
    return [*argv, "--config", str(config)] if config is not None else argv


def _step(name: StepName, argv: list[str], raw: Raw, found: Check) -> Step:
    """A report row; like the gate's, ``detail`` explains a failure and is empty on a pass."""
    return Step(
        name=name,
        argv=tuple(argv),
        exit_code=raw.exit_code,
        elapsed_ms=raw.elapsed_ms,
        peak_rss_bytes=raw.peak_rss_bytes,
        passed=found.passed,
        detail="" if found.passed else found.detail,
        numbers=found.numbers,
    )


def _generated(raw: Raw) -> Check:
    if raw.exit_code:
        return Check(False, f"lp-chaos exited {raw.exit_code}")
    return Check(True)


def _refuse(message: str) -> int:
    sys.stderr.write(f"scale-L00: refused: {message}\n")
    return EXIT_REFUSED


def run_scale(opts: Options, ops: Ops) -> int:
    """Run the steps ``opts`` asks for, write the report, return 0 PASS / 1 FAIL / 2 refused."""
    if opts.out.exists() and any(opts.out.iterdir()):
        if not opts.force:
            return _refuse(f"{opts.out} is not empty (use --force)")
        ops.remove(opts.out)
    runner = ops.runner(opts.out)
    refusal = preflight(opts.rows, determinism=opts.determinism, free_bytes=runner.disk_free_bytes)
    if refusal is not None:
        return _refuse(refusal)

    steps: list[Step] = []
    if opts.baseline_rows is not None:
        where = opts.out / "baseline"
        argv = generate_argv(opts.baseline_rows, where, opts.config)
        raw = ops.measure("baseline", argv)
        steps.append(_step("baseline", argv, raw, _generated(raw)))
        if not opts.keep:
            ops.remove(where)

    dataset = opts.out / "dataset"
    argv = generate_argv(opts.rows, dataset, opts.config)
    raw = ops.measure("generate", argv)
    generated = _step("generate", argv, raw, _generated(raw))
    steps.append(generated)
    if generated.passed:
        if opts.verify:
            argv = ["lp-verify", "--dataset", str(dataset)]
            raw = ops.measure("verify", argv)
            found = check_verify(Outcome(raw.exit_code, raw.output, raw.elapsed_ms))
            steps.append(_step("verify", argv, raw, found))
        if opts.determinism:
            again = opts.out / "again"
            argv = generate_argv(opts.rows, again, opts.config)
            raw = ops.measure("determinism", argv)
            outcome = Outcome(raw.exit_code, raw.output, raw.elapsed_ms)
            hashes = ("", "") if raw.exit_code else (ops.tree_hash(dataset), ops.tree_hash(again))
            steps.append(_step("determinism", argv, raw, check_determinism(outcome, *hashes)))
            if not opts.keep:
                ops.remove(again)
    if not opts.keep:
        ops.remove(dataset)

    budgets = Budgets()
    failed = evaluate(opts.rows, opts.baseline_rows, steps, budgets)
    report = build_report(
        head=ops.head(),
        runner=runner,
        rows=opts.rows,
        baseline_rows=opts.baseline_rows,
        config=str(opts.config) if opts.config is not None else DEFAULT_CONFIG,
        budgets=budgets,
        steps=steps,
        failed=failed,
    )
    opts.report.parent.mkdir(parents=True, exist_ok=True)
    opts.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", "utf-8")
    for s in steps:
        sys.stdout.write(
            f"scale-L00 {s.name}: exit {s.exit_code}, {s.elapsed_ms} ms, "
            f"peak RSS {s.peak_rss_bytes} bytes\n"
        )
    verdict = "PASS" if not failed else f"FAIL {', '.join(failed)}"
    sys.stdout.write(f"scale-L00: {opts.rows} rows {verdict} (report: {opts.report})\n")
    return 1 if failed else 0


class RealOps:  # the real commands; exercised end to end by the 2,500-row test
    def measure(self, name: StepName, argv: list[str]) -> Raw:
        with tempfile.TemporaryDirectory(prefix="lp-scale-") as scratch:
            record = Path(scratch) / f"{name}.json"
            command = [sys.executable, "-m", "tools.scale.child", "--rss-out", str(record), "--"]
            started = time.monotonic_ns()
            lines: list[str] = []
            with subprocess.Popen(
                [*command, *argv],
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            ) as process:
                assert process.stdout is not None  # noqa: S101 -- PIPE was requested
                for line in process.stdout:
                    lines.append(line)
                    sys.stdout.write(line)
            elapsed = (time.monotonic_ns() - started) // _NS_PER_MS
            peak: int | None = None
            if record.is_file():
                peak = int(json.loads(record.read_text("utf-8"))["peak_rss_bytes"])
            return Raw(process.returncode, "".join(lines), elapsed, peak)

    def tree_hash(self, path: Path) -> str:
        from ledgerproof.testing.chaos_generator.treehash import tree_sha256  # noqa: PLC0415

        return tree_sha256(path, lambda _: True)

    def remove(self, path: Path) -> None:
        if path.exists():
            shutil.rmtree(path)

    def runner(self, out: Path) -> RunnerInfo:
        return child.runner_info(out)

    def head(self) -> str:
        found = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
        )
        return found.stdout.strip() or "unknown"


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        msg = f"must be >= 1, got {value}"
        raise argparse.ArgumentTypeError(msg)
    return value


def parse_options(argv: list[str]) -> Options:
    parser = argparse.ArgumentParser(prog="python -m tools.scale")
    sub = parser.add_subparsers(dest="command", required=True)
    scale = sub.add_parser("run", help="measure one row count (CI only for 1M and above)")
    scale.add_argument("--rows", type=_positive, required=True)
    scale.add_argument("--out", type=Path, required=True)
    scale.add_argument("--report", type=Path, required=True)
    scale.add_argument("--verify", action="store_true")
    scale.add_argument("--determinism", action="store_true")
    scale.add_argument("--baseline-rows", type=_positive)
    scale.add_argument("--config", type=Path)
    scale.add_argument("--force", action="store_true")
    scale.add_argument("--keep", action="store_true")
    args = parser.parse_args(argv)
    return Options(
        rows=args.rows,
        out=args.out,
        report=args.report,
        verify=args.verify,
        determinism=args.determinism,
        baseline_rows=args.baseline_rows,
        config=args.config,
        force=args.force,
        keep=args.keep,
    )


def main(argv: list[str] | None = None) -> int:
    return run_scale(parse_options(sys.argv[1:] if argv is None else argv), RealOps())
