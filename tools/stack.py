"""Drive the local compose stack: pull, up (wait until healthy), down.

``up`` starts the stack with images already present (``make pull`` is a separate step,
plan D4) and polls ``docker compose ps`` until every long-running service is healthy and
every one-shot has exited 0. It prints ``stack healthy in N.Ns`` or, on failure or
timeout, each unready service's last 50 log lines, and exits 1.

``--file`` adds a compose file on top of the base one (repeatable), for a later layer's
services.

Usage: ``python -m tools.stack [--file PATH] {pull,up,down} [--timeout 180] [--volumes]``
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

from tools import check_compose, dev_env

ROOT: Final = Path(__file__).resolve().parents[1]
COMPOSE_DIR: Final = Path("infra/compose")
DEFAULT_TIMEOUT_S: Final = 180.0
LOG_TAIL: Final = "50"


class Runner(Protocol):
    def __call__(self, argv: list[str], *, capture: bool) -> subprocess.CompletedProcess[str]: ...


@dataclass(frozen=True, slots=True)
class ServiceState:
    service: str
    state: str
    health: str
    exit_code: int


@dataclass(frozen=True, slots=True)
class Verdict:
    failed: dict[str, str]
    pending: dict[str, str]

    @property
    def ready(self) -> bool:
        return not self.failed and not self.pending


def run_process(argv: list[str], *, capture: bool) -> subprocess.CompletedProcess[str]:
    """Default runner: list-argv subprocess, never a shell (the repo path has `&`)."""
    return subprocess.run(argv, capture_output=capture, text=True, encoding="utf-8", check=False)


def compose_argv(root: Path, *args: str, extra_files: Sequence[Path] = ()) -> list[str]:
    compose_dir = root / COMPOSE_DIR
    extra = [part for path in extra_files for part in ("-f", str(root / path))]
    return [
        "docker",
        "compose",
        "--project-directory",
        str(compose_dir),
        "-f",
        str(compose_dir / "docker-compose.yml"),
        *extra,
        "--env-file",
        str(compose_dir / ".env"),
        *args,
    ]


def merged_services(files: Sequence[Path]) -> dict[str, bool]:
    """Every service of the compose files, and whether it is a one-shot.

    Compose merges a service named in several files key by key, labels included, so a partial
    override must not hide what an earlier file said about the service.
    """
    labels: dict[str, dict[str, str]] = {}
    for path in files:
        for name, spec in check_compose.load_compose(path).get("services", {}).items():
            given = spec.get("labels", {})
            if not isinstance(given, dict):  # the list form, KEY=VALUE
                given = dict(str(item).partition("=")[::2] for item in given)
            labels.setdefault(name, {}).update(given)
    return {n: check_compose.is_oneshot({"labels": found}) for n, found in labels.items()}


def parse_ps(output: str) -> list[ServiceState]:
    """Parse ``docker compose ps --format json`` (NDJSON, or a JSON array on old builds)."""
    text = output.strip()
    if not text:
        return []
    rows = (
        json.loads(text)
        if text.startswith("[")
        else [json.loads(line) for line in text.splitlines() if line.strip()]
    )
    return [
        ServiceState(
            service=str(r["Service"]),
            state=str(r["State"]),
            health=str(r.get("Health") or ""),
            exit_code=int(r.get("ExitCode") or 0),
        )
        for r in rows
    ]


def evaluate(
    states: Sequence[ServiceState], *, services: Collection[str], oneshots: Collection[str]
) -> Verdict:
    """Classify every expected service as ready, pending or failed."""
    by_name = {s.service: s for s in states}
    failed: dict[str, str] = {}
    pending: dict[str, str] = {}
    for name in services:
        state = by_name.get(name)
        if state is None:
            pending[name] = "not created yet"
        elif name in oneshots:
            if state.state == "exited" and state.exit_code != 0:
                failed[name] = f"one-shot exited with code {state.exit_code}"
            elif state.state != "exited":
                pending[name] = "one-shot still running"
        elif state.state in {"exited", "dead"}:
            failed[name] = f"exited with code {state.exit_code}"
        elif state.health == "unhealthy":
            failed[name] = "unhealthy"
        elif state.health != "healthy":
            detail = state.health or "no health status yet"
            pending[name] = f"{state.state} ({detail})"
    return Verdict(failed=failed, pending=pending)


def wait_until_healthy(
    probe: Callable[[], Sequence[ServiceState]],
    *,
    services: Collection[str],
    oneshots: Collection[str],
    timeout_s: float,
    interval_s: float = 2.0,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    started_at: float | None = None,
) -> tuple[Verdict, float]:
    """Poll until ready, a definitive failure, or timeout; return (verdict, elapsed).

    ``elapsed`` and the timeout count from ``started_at`` when given (``up`` passes the
    instant before ``docker compose up``, which itself blocks on ``depends_on``).
    """
    start = monotonic() if started_at is None else started_at
    while True:
        verdict = evaluate(probe(), services=services, oneshots=oneshots)
        elapsed = monotonic() - start
        if verdict.ready or verdict.failed or elapsed >= timeout_s:
            return verdict, elapsed
        sleep(interval_s)


def main(
    argv: Sequence[str] | None = None,
    *,
    root: Path = ROOT,
    runner: Runner = run_process,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.stack")
    parser.add_argument(
        "--file", type=Path, action="append", default=[], help="extra compose file, on the base one"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("pull", help="pull pinned images and build derived ones")
    up = sub.add_parser("up", help="start the stack and wait until healthy")
    up.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S)
    down = sub.add_parser("down", help="stop the stack")
    down.add_argument("--volumes", action="store_true", help="also delete data volumes")
    args = parser.parse_args(argv)

    # Compose interpolates every ${VAR:?} even to pull, so the .env must exist first.
    dev_env.init(root / dev_env.ENV_FILE)

    def compose(*cmd: str, capture: bool = False) -> subprocess.CompletedProcess[str]:
        return runner(compose_argv(root, *cmd, extra_files=args.file), capture=capture)

    files = [check_compose.COMPOSE_FILE, *args.file]

    if args.command == "pull":
        if compose("pull", "--ignore-buildable").returncode != 0:
            return 1
        # Into the image store, not just BuildKit's cache: gate-L00 step 0 inspects them.
        for path in files:
            for base in check_compose.build_bases(root / path):
                if runner(["docker", "pull", base], capture=False).returncode != 0:
                    return 1
        return 0 if compose("build", "--pull").returncode == 0 else 1
    if args.command == "down":
        extra = ("--volumes",) if args.volumes else ()
        return compose("down", "--remove-orphans", *extra).returncode
    return _up(root, files, compose, timeout_s=args.timeout, monotonic=monotonic, sleep=sleep)


def _up(
    root: Path,
    files: Sequence[Path],
    compose: Callable[..., subprocess.CompletedProcess[str]],
    *,
    timeout_s: float,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
) -> int:
    merged = merged_services([root / path for path in files])
    services = list(merged)
    oneshots = {name for name, oneshot in merged.items() if oneshot}

    def probe() -> list[ServiceState]:
        return parse_ps(compose("ps", "--all", "--format", "json", capture=True).stdout)

    # Plan D4: the budget starts at `docker compose up` (images already pulled).
    started_at = monotonic()
    if compose("up", "--detach", "--pull", "never", "--no-build").returncode != 0:
        # Either an image is missing or a dependency failed its healthcheck: report both.
        print(
            "stack: `docker compose up` failed. If an image is missing, run `make pull` "
            "first (pulling is excluded from the start-up budget).",
            file=sys.stderr,
        )
        verdict = evaluate(probe(), services=services, oneshots=oneshots)
        elapsed = monotonic() - started_at
    else:
        verdict, elapsed = wait_until_healthy(
            probe,
            services=services,
            oneshots=oneshots,
            timeout_s=timeout_s,
            monotonic=monotonic,
            sleep=sleep,
            started_at=started_at,
        )
        if verdict.ready:
            print(f"stack healthy in {elapsed:.1f}s")
            return 0
    return _report(compose, verdict, elapsed)


def _report(
    compose: Callable[..., subprocess.CompletedProcess[str]], verdict: Verdict, elapsed: float
) -> int:
    problems = verdict.failed | verdict.pending
    print(f"stack: not healthy after {elapsed:.1f}s", file=sys.stderr)
    for name, reason in problems.items():
        print(f"  {name}: {reason}", file=sys.stderr)
    for name in problems:
        print(f"----- last {LOG_TAIL} log lines: {name}", file=sys.stderr)
        logs = compose("logs", "--no-color", "--tail", LOG_TAIL, name, capture=True)
        print(logs.stdout + logs.stderr, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
