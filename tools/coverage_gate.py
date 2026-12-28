"""Coverage gate (CLAUDE.md section 6).

* Overall: >= 90 % of (lines + branches) across everything coverage measured.
* Strict set (money, hash, oracle-check and policy paths): 100 % lines AND 100 % branches.
  A strict file that exists on disk but is missing from the report fails, because it
  was never imported by any test. A strict file not yet written is ignored until it lands.
* Stack-only set (``STACK_ONLY``): modules only the L01 stack can exercise. ``make test``
  prints them without counting them; ``gate-L01`` runs every L01 test together and holds each
  one to 90 % (``evaluate_stack_only``). A strict file can never be on this list.

Usage: ``python -m tools.coverage_gate [--report coverage.json] [--strict-only | --stack-only]``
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
    "services/ingestion/src/ledgerproof/ingestion/types.py",
    "services/ingestion/src/ledgerproof/ingestion/proof/commit.py",
    "services/ingestion/src/ledgerproof/ingestion/proof/merkle.py",
    "services/ingestion/src/ledgerproof/ingestion/proof/errors.py",
    "services/ingestion/src/ledgerproof/ingestion/decode/frames.py",
    "services/ingestion/src/ledgerproof/ingestion/decode/reference.py",
    "services/ingestion/src/ledgerproof/ingestion/store/crypto.py",
    "services/ingestion/src/ledgerproof/ingestion/store/kms.py",
    "services/ingestion/src/ledgerproof/ingestion/capture/totals.py",
    "services/ingestion/src/ledgerproof/ingestion/proof/manifest.py",
    "services/ingestion/src/ledgerproof/ingestion/proof/signing.py",
    "services/ingestion/src/ledgerproof/ingestion/proof/bundle.py",
    "services/ingestion/src/ledgerproof/ingestion/proof/landing.py",
    "services/ingestion/src/ledgerproof/ingestion/proof/cli.py",
)

# A trailing "/" lists every Python file below that directory.
_INGESTION = "services/ingestion/src/ledgerproof/ingestion"
STACK_ONLY: tuple[str, ...] = (
    f"{_INGESTION}/connectors/",
    f"{_INGESTION}/store/metadata.py",
    f"{_INGESTION}/store/objects.py",
    f"{_INGESTION}/store/migrate.py",
    f"{_INGESTION}/store/settings.py",
    f"{_INGESTION}/store/capture_store.py",
    f"{_INGESTION}/capture/pipeline.py",
    f"{_INGESTION}/capture/seal.py",
    f"{_INGESTION}/activities.py",
    "services/workflows/src/ledgerproof/workflows/ingest_run.py",
)


def is_stack_only(rel: str, stack_only: Sequence[str]) -> bool:
    return any(rel.startswith(e) if e.endswith("/") else rel == e for e in stack_only)


def stack_only_files(entry: str) -> list[str]:
    """The files in the repository that one ``STACK_ONLY`` entry names."""
    if not entry.endswith("/"):
        return [entry] if _exists_in_repo(entry) else []
    return sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / entry).rglob("*.py"))


def _strict_on_stack_only(strict: Sequence[str], stack_only: Sequence[str]) -> list[str]:
    return [
        f"{rel}: a strict module cannot be on the stack-only list"
        for rel in strict
        if is_stack_only(rel, stack_only)
    ]


def _counts(summary: Mapping[str, int]) -> tuple[int, int]:
    """Covered and total lines+branches."""
    return (
        summary["covered_lines"] + summary.get("covered_branches", 0),
        summary["num_statements"] + summary.get("num_branches", 0),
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
    stack_only: Sequence[str] | None = None,
    exists: Callable[[str], bool] = _exists_in_repo,
) -> list[str]:
    """Return human-readable failures (empty list == gate passes).

    ``strict`` defaults to the module-level ``STRICT_FILES`` resolved at call time.
    """
    strict = STRICT_FILES if strict is None else strict
    stack_only = STACK_ONLY if stack_only is None else stack_only
    summaries = _summaries(report)
    failures = _strict_on_stack_only(strict, stack_only)
    if not strict_only:
        counted = [_counts(s) for p, s in summaries.items() if not is_stack_only(p, stack_only)]
        covered = sum(c for c, _ in counted)
        total = sum(t for _, t in counted)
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


def evaluate_stack_only(
    report: Mapping[str, Any],
    *,
    strict: Sequence[str] | None = None,
    stack_only: Sequence[str] | None = None,
    files: Callable[[str], list[str]] = stack_only_files,
) -> list[str]:
    """Failures for the stack-only modules, on a report from all L01 tests run together.

    Each file is held to 90 % by itself, so a well covered one cannot hide another.
    """
    strict = STRICT_FILES if strict is None else strict
    stack_only = STACK_ONLY if stack_only is None else stack_only
    summaries = _summaries(report)
    failures = _strict_on_stack_only(strict, stack_only)
    for rel in (f for entry in stack_only for f in files(entry)):
        summary = summaries.get(rel)
        if summary is None:
            failures.append(f"{rel}: exists but has no coverage data (never imported by tests)")
            continue
        covered, total = _counts(summary)
        if covered * 100 < MIN_TOTAL_PERCENT * total:
            failures.append(
                f"{rel}: stack-only module at {covered}/{total} lines+branches "
                f"is below {MIN_TOTAL_PERCENT}%"
            )
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.coverage_gate")
    parser.add_argument("--report", default="coverage.json")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--strict-only", action="store_true")
    scope.add_argument(
        "--stack-only",
        action="store_true",
        help="gate-L01: hold each STACK_ONLY module to 90 %% on a report of every L01 test",
    )
    args = parser.parse_args(argv)
    path = Path(args.report)
    if not path.is_file():
        print(f"coverage report not found: {path} (run `make test`)", file=sys.stderr)
        return 2
    report = json.loads(path.read_text(encoding="utf-8"))
    if args.stack_only:
        failures = evaluate_stack_only(report)
        for failure in failures:
            print(f"COVERAGE GATE FAIL: {failure}")
        if not failures:
            print(f"coverage gate: OK (stack-only modules at >= {MIN_TOTAL_PERCENT}%)")
        return 1 if failures else 0
    failures = evaluate(report, strict_only=args.strict_only)
    for rel, summary in _summaries(report).items():
        if is_stack_only(rel, STACK_ONLY):
            covered, total = _counts(summary)
            print(f"coverage gate: not counted here (gate-L01): {rel} {covered}/{total}")
    for failure in failures:
        print(f"COVERAGE GATE FAIL: {failure}")
    if not failures:
        print("coverage gate: OK (total >= 90%, strict money/hash/oracle paths at 100%)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
