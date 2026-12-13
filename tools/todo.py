"""Placeholder for Makefile targets whose implementation lands in a later L00 task.

A target that is not built yet must FAIL (exit 2), never silently pass.
Removed once every target is implemented (plan Task 16).
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    task = args[0] if args else "?"
    print(f"not yet implemented: lands in L00 plan Task {task}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
