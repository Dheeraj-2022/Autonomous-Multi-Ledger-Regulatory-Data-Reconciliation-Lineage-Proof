"""Lint the GitHub Actions workflows with actionlint in a pinned, offline container.

Usage: ``python -m tools.actionlint`` (part of ``make lint``); exit 1 on any finding.

The image bundles shellcheck, so ``run:`` scripts are checked too, including script
injection from untrusted ``github.event`` fields. Only ``.github`` is mounted, read-only,
and the workflow files are passed explicitly so an empty directory cannot pass vacuously.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

IMAGE = (
    "rhysd/actionlint:1.7.12"
    "@sha256:b1934ee5f1c509618f2508e6eb47ee0d3520686341fec936f3b79331f9315667"
)
ROOT = Path(__file__).resolve().parents[1]


def workflow_files(root: Path) -> list[Path]:
    directory = root / ".github" / "workflows"
    files = sorted(p for p in directory.glob("*") if p.suffix in {".yml", ".yaml"})
    if not files:
        msg = f"no workflow files in {directory}"
        raise ValueError(msg)
    return files


def docker_argv(root: Path, files: list[Path]) -> list[str]:
    return [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "-v",
        f"{root / '.github'}:/repo/.github:ro",
        "-w",
        "/repo",
        IMAGE,
        "-no-color",
        *(f"/repo/.github/workflows/{f.name}" for f in files),
    ]


def main(argv: list[str] | None = None, *, root: Path = ROOT) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args:
        print("usage: python -m tools.actionlint", file=sys.stderr)
        return 2
    try:
        files = workflow_files(root)
    except ValueError as exc:
        print(f"actionlint refused: {exc}", file=sys.stderr)
        return 2
    return subprocess.run(docker_argv(root, files), check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
