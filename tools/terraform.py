"""Check the terraform module skeletons in a pinned, offline container. Nothing is applied.

Usage: ``python -m tools.terraform validate`` (CI job ``terraform``).

For each module under ``infra/terraform/modules``: ``fmt -check``, ``init -backend=false``,
``validate`` and ``test`` (the ``tests/*.tftest.hcl`` files, which prove each variable
validation rejects what it should). The module is mounted read-only and terraform's data
directory lives in the container's ``/tmp``, so nothing is written to the repository.
Every module is checked even after a failure, and all failures are reported.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

IMAGE = (
    "hashicorp/terraform:1.17.3"
    "@sha256:6d6999dfef9c3b8c2e2b34bd13cd8c5f856b17565933d505c62add4893891a0f"
)
ROOT = Path(__file__).resolve().parents[1]
MODULES_DIR = Path("infra/terraform/modules")
SCRIPT = (
    "set -e; "
    "terraform fmt -check -diff -recursive; "
    "terraform init -backend=false -input=false -no-color; "
    "terraform validate -no-color; "
    "terraform test -no-color"
)


def modules(root: Path) -> list[str]:
    directory = root / MODULES_DIR
    found = sorted(p.name for p in directory.iterdir() if p.is_dir()) if directory.is_dir() else []
    if not found:
        msg = f"no terraform modules in {directory}"
        raise ValueError(msg)
    return found


def docker_argv(module_dir: Path) -> list[str]:
    return [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "-e",
        "TF_DATA_DIR=/tmp/terraform",
        "-e",
        "TF_IN_AUTOMATION=1",
        "-e",
        "CHECKPOINT_DISABLE=1",
        "-v",
        f"{module_dir}:/module:ro",
        "-w",
        "/module",
        "--entrypoint",
        "sh",
        IMAGE,
        "-c",
        SCRIPT,
    ]


def main(argv: list[str] | None = None, *, root: Path = ROOT) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args != ["validate"]:
        print("usage: python -m tools.terraform validate", file=sys.stderr)
        return 2
    try:
        names = modules(root)
    except ValueError as exc:
        print(f"terraform refused: {exc}", file=sys.stderr)
        return 2
    failed: list[str] = []
    for name in names:
        print(f"== terraform: {name}", flush=True)
        if subprocess.run(docker_argv(root / MODULES_DIR / name), check=False).returncode:
            failed.append(name)
    if failed:
        print(f"terraform: FAILED: {', '.join(failed)}", file=sys.stderr)
        return 1
    print(f"terraform: {len(names)} modules OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
