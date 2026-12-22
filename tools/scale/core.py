"""Pure logic of the scale proof: budgets, the verdict, the disk pre-flight, the report.

Budgets are fixed before measuring (plan D1). Every comparison is integer or ``Fraction``
arithmetic: this file contains no float and no true division (guarded by a test).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Final, Literal

Number = int | str
StepName = Literal["baseline", "generate", "verify", "determinism"]

GIB: Final = 1 << 30
# Measured 2026-12-21: 100K rows of ledgers are 46.9 MiB on disk, about 492 bytes per row.
LEDGER_BYTES_PER_ROW: Final = 492
DISK_MARGIN: Final = Fraction(5, 4)
GENERATE_STEPS: Final[frozenset[str]] = frozenset({"baseline", "generate", "determinism"})
SCHEMA_PATH: Final = Path(__file__).with_name("scale-report.v1.schema.json")


@dataclass(frozen=True, slots=True)
class Budgets:
    """Plan D1. Peak RSS of every generate is bounded whatever the row count, and time grows
    at most ``time_slack`` times faster than rows against the baseline run."""

    generate_peak_rss_bytes: int = 3 * GIB // 2
    time_slack: Fraction = Fraction(6, 5)


@dataclass(frozen=True, slots=True)
class RunnerInfo:
    os: str
    cpu_count: int
    mem_total_bytes: int | None
    disk_free_bytes: int


@dataclass(frozen=True, slots=True)
class Step:
    """One measured command. ``passed`` is the step's own check: exit 0 and, for verify and
    determinism, an exact result."""

    name: StepName
    argv: tuple[str, ...]
    exit_code: int
    elapsed_ms: int
    peak_rss_bytes: int | None
    passed: bool
    detail: str
    numbers: Mapping[str, Number] = field(default_factory=dict)


def _find(steps: Sequence[Step], name: StepName) -> Step | None:
    return next((s for s in steps if s.name == name), None)


def evaluate(
    rows: int, baseline_rows: int | None, steps: Sequence[Step], budgets: Budgets
) -> list[str]:
    """The ids of every failed check, in step order; empty means PASS."""
    failed: list[str] = []
    for s in steps:
        if not s.passed or s.exit_code != 0:
            failed.append(f"{s.name}_failed")
        if s.peak_rss_bytes is None:
            failed.append(f"{s.name}_peak_rss_missing")
        elif s.name in GENERATE_STEPS and s.peak_rss_bytes > budgets.generate_peak_rss_bytes:
            failed.append(f"{s.name}_peak_rss_over_budget")
    generate = _find(steps, "generate")
    if generate is None:
        failed.append("generate_missing")
    if baseline_rows is not None:
        baseline = _find(steps, "baseline")
        if baseline is None:
            failed.append("baseline_missing")
        elif generate is not None:
            # elapsed / base_elapsed <= time_slack * rows / baseline_rows, cross-multiplied.
            limit = budgets.time_slack * rows * baseline.elapsed_ms
            if Fraction(generate.elapsed_ms * baseline_rows) > limit:
                failed.append("generate_superlinear_time")
    return failed


def need_bytes(rows: int, *, determinism: bool) -> int:
    """Disk the run needs at its peak: one dataset, or two side by side for determinism."""
    copies = 2 if determinism else 1
    return int(copies * rows * LEDGER_BYTES_PER_ROW * DISK_MARGIN)


def preflight(rows: int, *, determinism: bool, free_bytes: int) -> str | None:
    """A refusal message when the disk is too small, before anything is written."""
    need = need_bytes(rows, determinism=determinism)
    if free_bytes < need:
        return f"{rows} rows need {need} bytes of free disk; only {free_bytes} are free"
    return None


def build_report(
    *,
    head: str,
    runner: RunnerInfo,
    rows: int,
    baseline_rows: int | None,
    config: str,
    budgets: Budgets,
    steps: Sequence[Step],
    failed: Sequence[str],
) -> dict[str, object]:
    return {
        "schema_version": "scale-report.v1",
        "head": head,
        "runner": asdict(runner),
        "rows": rows,
        "baseline_rows": baseline_rows,
        "config": config,
        "budgets": {
            "generate_peak_rss_bytes": budgets.generate_peak_rss_bytes,
            "time_slack": str(budgets.time_slack),
        },
        "steps": [
            {
                "name": s.name,
                "argv": list(s.argv),
                "exit_code": s.exit_code,
                "elapsed_ms": s.elapsed_ms,
                "peak_rss_bytes": s.peak_rss_bytes,
                "passed": s.passed,
                "detail": s.detail,
                "numbers": dict(s.numbers),
            }
            for s in steps
        ],
        "result": "FAIL" if failed else "PASS",
        "failed_checks": list(failed),
    }


def load_schema() -> dict[str, object]:
    loaded = json.loads(SCHEMA_PATH.read_text("utf-8"))
    assert isinstance(loaded, dict)  # noqa: S101 -- the committed schema is an object
    return loaded
