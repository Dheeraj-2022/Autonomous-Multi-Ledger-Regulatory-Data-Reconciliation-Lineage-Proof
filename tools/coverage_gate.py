"""Coverage gate (CLAUDE.md section 6).

* Overall: >= 90 % of (lines + branches) across everything coverage measured.
* Strict set (money, hash, oracle-check and policy paths): 100 % lines AND 100 % branches.
  A strict file that exists on disk but is missing from the report fails, because it
  was never imported by any test. A strict file not yet written is ignored until it lands.

Usage: ``python -m tools.coverage_gate [--report coverage.json] [--strict-only]``
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MIN_TOTAL_PERCENT = 90

STRICT_FILES: tuple[str, ...] = (
    "libs/core/src/ledgerproof/core/money.py",
    "libs/core/src/ledgerproof/core/currency.py",
    "libs/core/src/ledgerproof/core/decimals.py",
    "libs/core/src/ledgerproof/core/canonical.py",
    "libs/core/src/ledgerproof/core/hashing.py",
    "libs/testing/src/ledgerproof/testing/chaos_generator/fees.py",
    "libs/testing/src/ledgerproof/testing/oracle/checks.py",
    "libs/testing/src/ledgerproof/testing/golden/labeling.py",
    "services/api/src/ledgerproof/api/readers/money.py",
    "services/api/src/ledgerproof/api/readers/integrity.py",
)


def _exists_in_repo(rel: str) -> bool:
    return (ROOT / rel).is_file()


def _summaries(report: Mapping[str, Any]) -> dict[str, Mapping[str, int]]:
    files: Mapping[str, Any] = report.get("files", {})
    return {path.replace("\\", "/"): data["summary"] for path, data in files.items()}


def evaluate(
    report: Mapping[str, Any],
    *,
    strict: Sequence[str] | None = None,
    strict_only: bool = False,
    exists: Callable[[str], bool] = _exists_in_repo,
) -> list[str]:
    """Return human-readable failures (empty list == gate passes).

    ``strict`` defaults to the module-level ``STRICT_FILES`` resolved at call time.
    """
    strict = STRICT_FILES if strict is None else strict
    summaries = _summaries(report)
    failures: list[str] = []
    if not strict_only:
        covered = sum(s["covered_lines"] + s.get("covered_branches", 0) for s in summaries.values())
        total = sum(s["num_statements"] + s.get("num_branches", 0) for s in summaries.values())
        if total and covered * 100 < MIN_TOTAL_PERCENT * total:
            failures.append(
                f"total coverage {covered}/{total} lines+branches is below {MIN_TOTAL_PERCENT}%"
            )
    for rel in strict:
        summary = summaries.get(rel)
        if summary is None:
            if exists(rel):
                failures.append(f"{rel}: exists but has no coverage data (never imported by tests)")
            continue
        lines = (summary["covered_lines"], summary["num_statements"])
        branches = (summary.get("covered_branches", 0), summary.get("num_branches", 0))
        if lines[0] != lines[1] or branches[0] != branches[1]:
            failures.append(
                f"{rel}: strict path needs 100% "
                f"(lines {lines[0]}/{lines[1]}, branches {branches[0]}/{branches[1]})"
            )
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.coverage_gate")
    parser.add_argument("--report", default="coverage.json")
    parser.add_argument("--strict-only", action="store_true")
    args = parser.parse_args(argv)
    path = Path(args.report)
    if not path.is_file():
        print(f"coverage report not found: {path} (run `make test`)", file=sys.stderr)
        return 2
    failures = evaluate(json.loads(path.read_text(encoding="utf-8")), strict_only=args.strict_only)
    for failure in failures:
        print(f"COVERAGE GATE FAIL: {failure}")
    if not failures:
        print("coverage gate: OK (total >= 90%, strict money/hash/oracle paths at 100%)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
