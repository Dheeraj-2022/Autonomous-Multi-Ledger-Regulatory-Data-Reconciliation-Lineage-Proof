"""Run the project's semgrep rules in a digest-pinned, network-isolated container.

Usage:
    python -m tools.semgrep          # scan the repo; exit 1 on any finding
    python -m tools.semgrep --test   # run the rule fixtures (tools/semgrep/rules/*.py)

The container gets ``--network=none`` and semgrep runs with ``--metrics=off``: source code
and telemetry never leave the machine. Only the scanned directories and the rules are
mounted (read-only). Mounting the whole repo (.git, .venv, node_modules) made a scan take
212 s instead of 9 s on Docker Desktop.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

IMAGE = (
    "semgrep/semgrep:1.189.0-nonroot"
    "@sha256:53864f6c866bafe12fb1563940bae79512eef9fa910c5ffd560cb9465ca3a34e"
)
ROOT = Path(__file__).resolve().parents[1]
RULES_DIR = "tools/semgrep/rules"
# Rule `paths:` decide what each rule applies to; these are just the trees worth reading.
# The rule fixtures (tools/semgrep/rules/*.py) are deliberately outside every target.
SCAN_TARGETS = ("libs", "services", "tools/tests", "infra")


def docker_argv(root: Path, semgrep_args: Sequence[str], mounts: Sequence[str]) -> list[str]:
    """``docker run`` argv mounting each ``root/<m>`` read-only at ``/src/<m>``."""
    volumes: list[str] = []
    for mount in mounts:
        volumes += ["-v", f"{root / mount}:/src/{mount}:ro"]
    return [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "-e",
        "SEMGREP_ENABLE_VERSION_CHECK=0",
        "-e",
        "SEMGREP_SEND_METRICS=off",
        *volumes,
        "-w",
        "/src",
        IMAGE,
        "semgrep",
        *semgrep_args,
    ]


def scan_args(targets: Sequence[str]) -> list[str]:
    return [
        "scan",
        "--config",
        RULES_DIR,
        "--error",
        "--metrics=off",
        "--disable-version-check",
        "--quiet",
        *targets,
    ]


def test_args() -> list[str]:
    return ["scan", "--test", "--metrics=off", "--disable-version-check", RULES_DIR]


def rule_fixture_pairs(root: Path) -> list[tuple[Path, Path]]:
    """Pair every ``<rule>.yaml`` with its ``<rule>.py`` fixture; refuse gaps or emptiness.

    Without this, ``semgrep --test`` on an empty or half-populated directory passes
    vacuously.
    """
    rules_dir = root / RULES_DIR
    rules = {p.stem: p for p in rules_dir.glob("*.yaml")}
    fixtures = {p.stem: p for p in rules_dir.glob("*.py")}
    if not rules:
        msg = f"no semgrep rules in {rules_dir}"
        raise ValueError(msg)
    if missing := sorted(rules.keys() - fixtures.keys()):
        msg = f"rules without fixture: {missing}"
        raise ValueError(msg)
    if orphans := sorted(fixtures.keys() - rules.keys()):
        msg = f"fixtures without rule: {orphans}"
        raise ValueError(msg)
    return [(rules[name], fixtures[name]) for name in sorted(rules)]


def present_targets(root: Path, targets: Sequence[str] = SCAN_TARGETS) -> list[str]:
    return [t for t in targets if (root / t).is_dir()]


def main(argv: list[str] | None = None, *, root: Path = ROOT) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["--test"]:
        try:
            rule_fixture_pairs(root)
        except ValueError as exc:
            print(f"semgrep --test refused: {exc}", file=sys.stderr)
            return 2
        cmd = docker_argv(root, test_args(), [RULES_DIR])
    elif not args:
        targets = present_targets(root)
        cmd = docker_argv(root, scan_args(targets), [*targets, RULES_DIR])
    else:
        print("usage: python -m tools.semgrep [--test]", file=sys.stderr)
        return 2
    return subprocess.run(cmd, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
