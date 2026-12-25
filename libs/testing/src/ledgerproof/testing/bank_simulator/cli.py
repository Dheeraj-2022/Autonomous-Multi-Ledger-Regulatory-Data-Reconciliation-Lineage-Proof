"""``lpi-sim``: write one simulated ledger in its canonical bytes.

    lpi-sim --seed INT --lines INT [--fault NAME ...] --out PATH

Prints only the file's SHA-256 and its line count. An existing file is never overwritten.
Exit codes: 0 written; 2 wrong usage, or a file that cannot be created.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from ledgerproof.core.hashing import sha256_hex
from ledgerproof.testing.bank_simulator.faults import Fault
from ledgerproof.testing.bank_simulator.generate import simulate

__all__ = ["main"]

EXIT_OK: Final = 0
EXIT_USAGE: Final = 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lpi-sim", description="Bank-ledger simulator (L01).")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--lines", type=int, required=True)
    parser.add_argument(
        "--fault", action="append", default=[], choices=[fault.value for fault in Fault]
    )
    parser.add_argument("--out", type=Path, required=True, metavar="PATH")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    out: Path = args.out
    try:
        ledger = simulate(args.seed, args.lines, frozenset(Fault(name) for name in args.fault))
        data = ledger.to_bytes()
        with out.open("xb") as handle:
            handle.write(data)
    except (ValueError, OSError) as exc:
        sys.stderr.write(f"lpi-sim: {exc}\n")
        return EXIT_USAGE
    sys.stdout.write(f"sha256 {sha256_hex(data)}\nlines {len(ledger.lines)}\n")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
