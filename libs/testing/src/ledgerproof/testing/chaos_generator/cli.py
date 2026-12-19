"""``lp-chaos generate``: write one seeded chaos dataset (plan Task 14).

    lp-chaos generate --seed INT [--rows INT] [--out DIR] [--config PATH]
                      [--injection-rate DEC] [--min-per-subtype N]
                      [--evidence all|none] [--workers N] [--force]

The default ``--out`` is ``out/chaos/seed-<seed>-rows-<rows>`` under the working
directory. A non-empty ``--out`` is refused unless ``--force`` is given, and even then only
when it holds nothing but an earlier dataset's entries: ``--force`` never deletes a
directory this tool did not write.

Exit codes: 0 written; 2 the config is invalid or the generator cannot honour it; 64 wrong
usage (including a refused ``--out``).
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from collections.abc import Callable, Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Final, NoReturn

from ledgerproof.core.taxonomy import BreakSubtype
from ledgerproof.testing.chaos_generator.calendar import CalendarRangeError
from ledgerproof.testing.chaos_generator.config import (
    REPO_ROOT,
    ConfigError,
    GeneratorConfig,
    load_generator_config,
)
from ledgerproof.testing.chaos_generator.inject.allocation import InjectionCapacityError
from ledgerproof.testing.chaos_generator.model import GenerationError
from ledgerproof.testing.chaos_generator.plan import PlanError
from ledgerproof.testing.chaos_generator.run import RunSummary, generate
from ledgerproof.testing.chaos_generator.run_record import RUN_JSON

__all__ = ["DATASET_ENTRIES", "default_out", "main"]

EXIT_OK: Final = 0
EXIT_INVALID: Final = 2
EXIT_USAGE: Final = 64
DEFAULT_ROWS: Final = 100_000
DEFAULT_CONFIG: Final = REPO_ROOT / "config" / "generator" / "default.v1.yaml"
MAX_DEFAULT_WORKERS: Final = 8
#: The top-level entries ``generate`` writes. ``--force`` deletes a directory holding only these.
DATASET_ENTRIES: Final = frozenset(
    {"ledgers", "reference", "manifest", "run", "evidence", RUN_JSON}
)
_NS_PER_MS: Final = 1_000_000
_MS_PER_S: Final = 1_000
_INVALID: Final = (
    ConfigError,
    GenerationError,
    PlanError,
    InjectionCapacityError,
    CalendarRangeError,
)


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


def _rate(text: str) -> Decimal:
    """A decimal fraction in 0..1 (``"0.005"``, ``"5e-3"``), written back in plain notation."""
    try:
        value = Decimal(text)
    except InvalidOperation:
        msg = f"not a decimal number: {text!r}"
        raise argparse.ArgumentTypeError(msg) from None
    if not value.is_finite() or value.is_signed() or value > 1:
        msg = f"must be a decimal fraction within 0..1, got {text!r}"
        raise argparse.ArgumentTypeError(msg)
    return Decimal(format(value, "f"))


def _parser() -> _Parser:
    parser = _Parser(prog="lp-chaos", description="Seeded chaos dataset generator (L00).")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    gen = commands.add_parser("generate", help="write one dataset")
    gen.add_argument("--seed", type=_count(0), required=True)
    gen.add_argument("--rows", type=_count(1), default=DEFAULT_ROWS)
    gen.add_argument("--out", type=Path, metavar="DIR")
    gen.add_argument("--config", type=Path, default=DEFAULT_CONFIG, metavar="PATH")
    gen.add_argument("--injection-rate", type=_rate, metavar="DEC")
    gen.add_argument("--min-per-subtype", type=_count(1), metavar="N")
    gen.add_argument("--evidence", choices=["all", "none"], default="all")
    gen.add_argument(
        "--workers", type=_count(1), default=min(MAX_DEFAULT_WORKERS, os.cpu_count() or 1)
    )
    gen.add_argument("--force", action="store_true", help="replace an earlier dataset")
    return parser


def default_out(seed: int, rows: int) -> Path:
    return Path("out") / "chaos" / f"seed-{seed}-rows-{rows}"


def _clear(out: Path, *, force: bool, parser: _Parser) -> None:
    """Make ``out`` absent or empty, or refuse."""
    if not out.exists():
        return
    if not out.is_dir():
        parser.error(f"--out {out} is not a directory")
    entries = sorted(entry.name for entry in out.iterdir())
    if not entries:
        return
    if not force:
        parser.error(f"--out {out} is not empty (pass --force to replace an earlier dataset)")
    foreign = [name for name in entries if name not in DATASET_ENTRIES]
    if foreign:
        parser.error(
            f"--out {out} holds {', '.join(foreign)}, which lp-chaos did not write: "
            "--force only replaces an earlier dataset"
        )
    shutil.rmtree(out)


def _effective(args: argparse.Namespace) -> GeneratorConfig:
    cfg = load_generator_config(args.config)
    overrides: dict[str, object] = {}
    if args.injection_rate is not None:
        overrides["injection_rate"] = args.injection_rate
    if args.min_per_subtype is not None:
        overrides["min_per_subtype"] = args.min_per_subtype
    if not overrides:
        return cfg
    return GeneratorConfig.model_validate({**cfg.model_dump(), **overrides})


def _elapsed(nanoseconds: int) -> str:
    millis = nanoseconds // _NS_PER_MS
    return f"{millis // _MS_PER_S}.{millis % _MS_PER_S:03d} s"


def _report(summary: RunSummary, out: Path, nanoseconds: int) -> str:
    counts = summary.breaks
    lines = [f"{subtype.value:<28} {counts.get(subtype.value, 0)}" for subtype in BreakSubtype]
    lines.append(f"{'total':<28} {sum(summary.breaks.values())}")
    lines.append(f"rows {summary.rows}, batches {summary.batches}, documents {summary.documents}")
    lines.append(f"out {out}")
    lines.append(f"elapsed {_elapsed(nanoseconds)}")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    out: Path = args.out if args.out is not None else default_out(args.seed, args.rows)
    started = time.perf_counter_ns()
    try:
        cfg = _effective(args)
        _clear(out, force=args.force, parser=parser)
        summary = generate(
            args.seed,
            args.rows,
            out,
            cfg,
            evidence=args.evidence == "all",
            workers=args.workers,
        )
    except _INVALID as exc:
        sys.stderr.write(f"lp-chaos: {exc}\n")
        return EXIT_INVALID
    sys.stdout.write(_report(summary, out, time.perf_counter_ns() - started))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
