"""``lp-verify --dataset DIR``: exit 0 iff the oracle finds exactly the manifest.

Exit codes: 0 exact; 1 a missing, extra or mismatched break; 2 the dataset breaks its
contract or has no readable manifest; 64 wrong usage.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Final, NoReturn

from ledgerproof.core.taxonomy import BreakSubtype
from ledgerproof.testing.oracle import ContractViolationError, OracleBreak, run_oracle
from ledgerproof.testing.verify.compare import Comparison, compare
from ledgerproof.testing.verify.manifest_reader import ManifestError, read_manifest

_USAGE_ERROR: Final = 64
_MAX_LISTED: Final = 20


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(_USAGE_ERROR, f"{self.prog}: error: {message}\n")


def _recall(result: Comparison) -> str:
    """Percent of labels found, floored to 0.1 so that only a full match shows 100.0."""
    if result.labelled == 0:
        return "n/a (no labels)"
    per_mille = 1000 * (result.labelled - len(result.missing)) // result.labelled
    return f"{per_mille // 10}.{per_mille % 10} %"


def render(labels: Sequence[OracleBreak], found: Sequence[OracleBreak], result: Comparison) -> str:
    subtype_of = {label.break_key: label.subtype for label in labels}
    columns = [
        Counter(item.subtype for item in labels),
        Counter(item.subtype for item in found),
        Counter(item.subtype for item in result.missing),
        Counter(item.subtype for item in result.extra),
        Counter(subtype_of[key] for key in {d.break_key for d in result.mismatched}),
    ]
    lines = [f"{'sub-type':<30}{'labels':>8}{'found':>8}{'missing':>9}{'extra':>7}{'differ':>8}"]
    lines += [
        f"{subtype.value:<30}{columns[0][subtype]:>8}{columns[1][subtype]:>8}"
        f"{columns[2][subtype]:>9}{columns[3][subtype]:>7}{columns[4][subtype]:>8}"
        for subtype in BreakSubtype
    ]
    details = [f"missing     {item.break_key} {item.subtype}" for item in result.missing]
    details += [f"extra       {item.break_key} {item.subtype}" for item in result.extra]
    details += [
        f"mismatched  {d.break_key} {d.field}: labelled {d.expected}, found {d.found}"
        for d in result.mismatched
    ]
    lines += details[:_MAX_LISTED]
    if len(details) > _MAX_LISTED:
        lines.append(f"... and {len(details) - _MAX_LISTED} more")
    lines.append(
        f"recall {_recall(result)}, missing {len(result.missing)}, "
        f"extra {len(result.extra)}, mismatched {len(result.mismatched)}"
    )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = _Parser(prog="lp-verify", description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        labels = read_manifest(args.dataset)
        found = run_oracle(args.dataset)
    except (ManifestError, ContractViolationError) as exc:
        sys.stderr.write(f"lp-verify: {exc}\n")
        return 2
    result = compare(labels, found)
    sys.stdout.write(render(labels, found, result))
    return 0 if result.is_exact else 1
