"""Run the workbench TypeScript toolchain through ``node`` directly.

pnpm's ``.cmd`` shims are fragile when the repository path contains ``&`` (it does on
the reference Windows host), so we invoke the JS entrypoints with ``node`` ourselves.

Usage: ``python -m tools.ts {typecheck|lint|fmt}``
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKBENCH = ROOT / "apps" / "workbench"


def _node() -> str:
    return shutil.which("node") or "node"


def commands(action: str) -> list[list[str]]:
    """Return the argv lists to run for ``action``."""
    modules = WORKBENCH / "node_modules"
    tsc = str(modules / "typescript" / "bin" / "tsc")
    eslint = str(modules / "eslint" / "bin" / "eslint.js")
    if action == "typecheck":
        return [[_node(), tsc, "--noEmit", "-p", str(WORKBENCH)]]
    if action == "lint":
        return [[_node(), eslint, "--max-warnings=0", "."]]
    if action == "fmt":
        return [[_node(), eslint, "--fix", "."]]
    msg = f"unknown action {action!r}"
    raise ValueError(msg)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python -m tools.ts {typecheck|lint|fmt}", file=sys.stderr)
        return 2
    for cmd in commands(args[0]):
        code = subprocess.run(cmd, cwd=WORKBENCH, check=False).returncode
        if code != 0:
            return code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
