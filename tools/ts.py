"""Run the workbench TypeScript toolchain through ``node`` directly.

pnpm's ``.cmd`` shims are fragile when the repository path contains ``&`` (it does on
the reference Windows host), so we invoke the JS entrypoints with ``node`` ourselves.

Usage: ``python -m tools.ts {typecheck|lint|fmt|test|build|dev|preview|gen-api [--check]}``
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKBENCH = ROOT / "apps" / "workbench"
ACTIONS = ("typecheck", "lint", "fmt", "test", "build", "dev", "preview", "gen-api")
USAGE = "usage: python -m tools.ts {typecheck|lint|fmt|test|build|dev|preview|gen-api [--check]}"


def _node() -> str:
    return shutil.which("node") or "node"


def commands(action: str, extra: Sequence[str] = ()) -> list[list[str]]:
    """Return the argv lists to run for ``action``."""
    modules = WORKBENCH / "node_modules"
    tsc = str(modules / "typescript" / "bin" / "tsc")
    eslint = str(modules / "eslint" / "bin" / "eslint.js")
    vitest = str(modules / "vitest" / "vitest.mjs")
    vite = str(modules / "vite" / "bin" / "vite.js")
    gen_api = str(WORKBENCH / "scripts" / "gen-api.mjs")
    if action not in ACTIONS:
        msg = f"unknown action {action!r}"
        raise ValueError(msg)
    if action == "gen-api":
        if any(arg != "--check" for arg in extra):
            msg = f"unsupported gen-api arguments {list(extra)!r}; only --check"
            raise ValueError(msg)
        return [[_node(), gen_api, *extra]]
    if extra:
        msg = f"{action} takes no extra arguments"
        raise ValueError(msg)
    table: dict[str, list[list[str]]] = {
        "typecheck": [[_node(), tsc, "--noEmit", "-p", str(WORKBENCH)]],
        "lint": [[_node(), eslint, "--max-warnings=0", "."]],
        "fmt": [[_node(), eslint, "--fix", "."]],
        "test": [[_node(), vitest, "run"]],
        "build": [[_node(), vite, "build"]],
        "dev": [[_node(), vite]],
        "preview": [[_node(), vite, "preview"]],
    }
    return table[action]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        cmds = commands(args[0], args[1:])
    except ValueError as exc:
        print(f"{exc}\n{USAGE}", file=sys.stderr)
        return 2
    for cmd in cmds:
        code = subprocess.run(cmd, cwd=WORKBENCH, check=False).returncode
        if code != 0:
            return code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
