"""Print documented Makefile targets (lines of the form ``target: ... ## description``)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

_TARGET = re.compile(r"^([A-Za-z0-9_-]+):[^=]*?##\s*(.+)$")


def targets(makefile: Path) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for line in makefile.read_text(encoding="utf-8").splitlines():
        match = _TARGET.match(line)
        if match:
            found.append((match.group(1), match.group(2).strip()))
    return found


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    makefile = Path(args[0]) if args else Path("Makefile")
    rows = targets(makefile)
    width = max(len(name) for name, _ in rows)
    print("Ledgerproof make targets:")
    for name, desc in rows:
        print(f"  {name.ljust(width)}  {desc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
