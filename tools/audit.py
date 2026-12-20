"""Audit locked dependencies for known vulnerabilities (``make audit``).

Python: ``uv export`` writes every locked third-party package, with hashes, from all
workspace members and dependency groups; ``pip-audit`` checks that exact set without
resolving anything itself (``--disable-pip --require-hashes``). JavaScript: ``pnpm audit``
over ``pnpm-lock.yaml``, failing on high or critical advisories.

Both audits always run, so a Python finding cannot hide a JavaScript one. Exit 0 only if
both are clean; 1 on any finding or failure; 2 if a required tool is missing.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

Runner = Callable[[list[str], Path], int]
Which = Callable[[str], str | None]


def run(argv: list[str], cwd: Path) -> int:
    return subprocess.run(argv, cwd=cwd, check=False).returncode


def export_argv(uv: str, output: Path) -> list[str]:
    return [
        uv,
        "export",
        "--frozen",
        "--all-packages",
        "--all-groups",
        "--no-emit-workspace",
        "--format",
        "requirements-txt",
        "--no-header",
        "--quiet",
        "--output-file",
        str(output),
    ]


def pip_audit_argv(requirements: Path) -> list[str]:
    return [
        sys.executable,
        "-m",
        "pip_audit",
        "--strict",
        "--disable-pip",
        "--require-hashes",
        "--progress-spinner",
        "off",
        "--requirement",
        str(requirements),
    ]


def pnpm_audit_argv(pnpm: str) -> list[str]:
    return [pnpm, "audit", "--audit-level", "high"]


def main(
    argv: list[str] | None = None,
    *,
    root: Path = ROOT,
    runner: Runner = run,
    which: Which = shutil.which,
) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args:
        print("usage: python -m tools.audit", file=sys.stderr)
        return 2
    tools: dict[str, str] = {}
    for name in ("uv", "pnpm"):
        found = which(name)
        if found is None:
            print(f"audit: {name} not found on PATH", file=sys.stderr)
            return 2
        tools[name] = found

    with tempfile.TemporaryDirectory(prefix="lp-audit-") as tmp:
        requirements = Path(tmp) / "requirements.txt"
        if runner(export_argv(tools["uv"], requirements), root) != 0:
            print("audit: uv export failed", file=sys.stderr)
            return 1
        python_ok = runner(pip_audit_argv(requirements), root) == 0
    javascript_ok = runner(pnpm_audit_argv(tools["pnpm"]), root) == 0

    verdict = {True: "OK", False: "FAILED"}
    print(f"audit: python {verdict[python_ok]}, javascript {verdict[javascript_ok]}")
    return 0 if python_ok and javascript_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
