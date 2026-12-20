"""Scan the full git history for secrets with gitleaks in a pinned, offline container.

Usage: ``python -m tools.gitleaks`` (``make secrets-scan``); exit 1 if any leak is found.

Only ``.git`` and ``.gitleaks.toml`` are mounted, read-only, and the container has no
network: history never leaves the machine. Findings are printed with ``--redact`` so a leak
is located (commit, file, line, rule) without being copied into logs.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

IMAGE = (
    "ghcr.io/gitleaks/gitleaks:v8.30.1"
    "@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f"
)
ROOT = Path(__file__).resolve().parents[1]
CONFIG = ".gitleaks.toml"


def docker_argv(root: Path) -> list[str]:
    return [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "-v",
        f"{root / '.git'}:/repo/.git:ro",
        "-v",
        f"{root / CONFIG}:/repo/{CONFIG}:ro",
        "-w",
        "/repo",
        IMAGE,
        "git",
        "--redact",
        "--no-banner",
        "--no-color",
        "--verbose",
        "--exit-code",
        "1",
        "--config",
        f"/repo/{CONFIG}",
        "/repo",
    ]


def main(argv: list[str] | None = None, *, root: Path = ROOT) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args:
        print("usage: python -m tools.gitleaks", file=sys.stderr)
        return 2
    if not (root / ".git").is_dir():
        print(f"gitleaks: no .git directory in {root}", file=sys.stderr)
        return 2
    if not (root / CONFIG).is_file():
        print(f"gitleaks: {CONFIG} not found in {root}", file=sys.stderr)
        return 2
    return subprocess.run(docker_argv(root), check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
