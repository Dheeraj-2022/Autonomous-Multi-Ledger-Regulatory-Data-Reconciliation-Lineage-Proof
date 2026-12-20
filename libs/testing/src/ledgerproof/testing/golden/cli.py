"""``lp-golden``: build, validate and write the schemas of the golden set (plan Task 15).

    lp-golden build --dataset DIR [--out DIR] [--n 100] [--min-per-subtype 6] [--seed 42]
    lp-golden validate FILE [--schema FILE] [--records 100] [--min-per-subtype 6]
    lp-golden write-schemas

``build`` writes ``golden.jsonl``, ``golden.schema.json`` and ``source_run.json`` to
``--out`` (default ``evals/golden/v1``). ``validate`` reads the schema next to the file
unless ``--schema`` is given. ``write-schemas`` regenerates the policy-config schemas in
``config/schemas``.

Exit codes: 0 success; 1 the golden file has problems; 2 an input is unreadable or cannot
yield the golden set; 64 wrong usage.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, NoReturn

from pyarrow import ArrowException
from pydantic import BaseModel

from ledgerproof.testing.chaos_generator.config import (
    REPO_ROOT,
    SCHEMA_DIR,
    ConfigError,
    schema_text,
)
from ledgerproof.testing.golden.build import GoldenBuildError, build_golden, write_golden
from ledgerproof.testing.golden.labeling import LabelingError, load_labeling, load_materiality
from ledgerproof.testing.golden.models import (
    GoldenLabelingConfig,
    GoldenRecordV1,
    MaterialityConfig,
)
from ledgerproof.testing.golden.validate import validate_golden

__all__ = ["CONFIG_SCHEMAS", "main"]

EXIT_OK: Final = 0
EXIT_PROBLEMS: Final = 1
EXIT_INVALID: Final = 2
EXIT_USAGE: Final = 64
DEFAULT_OUT: Final = REPO_ROOT / "evals" / "golden" / "v1"
CONFIG_SCHEMAS: Final[dict[str, type[BaseModel]]] = {
    "materiality.v1.schema.json": MaterialityConfig,
    "golden_labeling.v1.schema.json": GoldenLabelingConfig,
}
_MAX_LISTED: Final = 30


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{self.prog}: error: {message}\n")


def _count(minimum: int) -> Callable[[str], int]:
    def parse(text: str) -> int:
        try:
            value = int(text, 10)
        except ValueError:
            msg = f"not an integer: {text!r}"
            raise argparse.ArgumentTypeError(msg) from None
        if value < minimum:
            msg = f"must be at least {minimum}, got {value}"
            raise argparse.ArgumentTypeError(msg)
        return value

    return parse


def _parser() -> _Parser:
    parser = _Parser(prog="lp-golden", description="Golden set v1 (L00).")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    build = commands.add_parser("build", help="build the golden set from a dataset")
    build.add_argument("--dataset", type=Path, required=True, metavar="DIR")
    build.add_argument("--out", type=Path, default=DEFAULT_OUT, metavar="DIR")
    build.add_argument("--n", type=_count(12), default=100)
    build.add_argument("--min-per-subtype", type=_count(1), default=6)
    build.add_argument("--seed", type=_count(0), default=42)
    check = commands.add_parser("validate", help="validate a golden JSONL file")
    check.add_argument("file", type=Path, metavar="FILE")
    check.add_argument("--schema", type=Path, metavar="FILE")
    check.add_argument("--records", type=_count(1), default=100)
    check.add_argument("--min-per-subtype", type=_count(1), default=6)
    commands.add_parser("write-schemas", help="regenerate config/schemas for the policy configs")
    return parser


def _build(args: argparse.Namespace) -> int:
    golden = build_golden(
        args.dataset, n=args.n, min_per_subtype=args.min_per_subtype, seed=args.seed
    )
    write_golden(golden, args.out, schema_text(GoldenRecordV1))
    verdicts = [record.expected_cedar_verdict for record in golden.records]
    sys.stdout.write(
        f"wrote {len(golden.records)} records to {args.out} "
        f"(ALLOW {verdicts.count('ALLOW')}, DENY {verdicts.count('DENY')})\n"
    )
    return EXIT_OK


def _validate(args: argparse.Namespace) -> int:
    path: Path = args.file
    schema: Path = args.schema or path.parent / "golden.schema.json"
    report = validate_golden(
        path,
        schema,
        labeling=load_labeling(),
        materiality=load_materiality(),
        expect_records=args.records,
        min_per_subtype=args.min_per_subtype,
    )
    lines = [f"{name:<30}{count:>5}" for name, count in report.per_subtype.items()]
    present = sum(1 for count in report.per_subtype.values() if count)
    lines.append(f"{report.records} records, {present}/{len(report.per_subtype)} sub-types")
    lines += [f"problem: {problem}" for problem in report.problems[:_MAX_LISTED]]
    if len(report.problems) > _MAX_LISTED:
        lines.append(f"... and {len(report.problems) - _MAX_LISTED} more")
    lines.append("OK" if report.ok else f"FAILED: {len(report.problems)} problem(s)")
    sys.stdout.write("\n".join(lines) + "\n")
    return EXIT_OK if report.ok else EXIT_PROBLEMS


def _write_schemas() -> int:
    for name, model in CONFIG_SCHEMAS.items():
        (SCHEMA_DIR / name).write_text(schema_text(model), encoding="utf-8", newline="\n")
    sys.stdout.write(f"wrote {len(CONFIG_SCHEMAS)} schemas to {SCHEMA_DIR}\n")
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "build":
            return _build(args)
        if args.command == "validate":
            return _validate(args)
        return _write_schemas()
    except (
        OSError,
        ArrowException,
        ConfigError,
        GoldenBuildError,
        LabelingError,
    ) as exc:
        sys.stderr.write(f"lp-golden: {exc}\n")
        return EXIT_INVALID
