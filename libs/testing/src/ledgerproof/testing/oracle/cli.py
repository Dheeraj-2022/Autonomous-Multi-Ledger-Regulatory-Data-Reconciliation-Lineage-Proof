"""``lp-oracle run --dataset DIR [--out FILE]``: find every break of a dataset.

Prints the number of breaks per sub-type. ``--out`` writes one RFC 8785 JSON line per
break, sorted by ``break_key``. Exit status: 0 success (with or without breaks), 2 the
dataset violates ledger-files.v1, 64 usage error.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Final, NoReturn

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.core.taxonomy import BreakSubtype
from ledgerproof.testing.oracle.oracle import run_oracle
from ledgerproof.testing.oracle.records import ContractViolationError, OracleBreak

__all__ = ["main"]

EXIT_OK: Final = 0
EXIT_CONTRACT_VIOLATION: Final = 2
EXIT_USAGE: Final = 64


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        """argparse exits 2, which here means a contract violation."""
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{self.prog}: error: {message}\n")


def _parser() -> _Parser:
    parser = _Parser(prog="lp-oracle", description="Independent break oracle (ADR-0002).")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="find every break of one dataset")
    run.add_argument("--dataset", type=Path, required=True, metavar="DIR")
    run.add_argument("--out", type=Path, metavar="FILE", help="write one JSON line per break")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    arguments = parser.parse_args(argv)
    dataset: Path = arguments.dataset
    out: Path | None = arguments.out
    if not dataset.is_dir():
        parser.error(f"--dataset {dataset} is not a directory")
    if out is not None and (out.is_dir() or not out.parent.is_dir()):
        parser.error(f"--out {out} is not a file in an existing directory")
    try:
        breaks = run_oracle(dataset)
    except ContractViolationError as exc:
        sys.stderr.write(f"contract violation: {exc}\n")
        return EXIT_CONTRACT_VIOLATION
    if out is not None:
        out.write_bytes(b"".join(canonical_bytes(asdict(item)) + b"\n" for item in breaks))
    sys.stdout.write(_counts(breaks))
    return EXIT_OK


def _counts(breaks: Sequence[OracleBreak]) -> str:
    counts = Counter(item.subtype for item in breaks)
    lines = [(subtype.value, counts[subtype]) for subtype in BreakSubtype]
    lines.append(("total", len(breaks)))
    return "".join(f"{name:<28} {count}\n" for name, count in lines)
