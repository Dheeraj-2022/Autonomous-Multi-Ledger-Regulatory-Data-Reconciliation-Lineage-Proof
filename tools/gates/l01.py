"""gate-L01: the Layer 01 exit gate, one phase at a time (plan Task 11, P6).

Phase 1 proves the thin slice from source to verified snapshot. Its steps run in order and
the gate stops at the first failure:

0. images        every pinned image of the base and the L01 compose files is present
1. stack         the stack with the L01 additions is healthy within 180 s, and migrated
2. check         `make check`, then every ingestion and workflow test together, with each
                 stack-only module held to 90 % (`tools.coverage_gate --stack-only`)
3. conformance   the PostgreSQL connector passes the connector checks on the simulated bank
4. slice         seed 7, 20,000 lines: a durable run ends `SEALED` and `COMPLETE`; the
                 exported landing and one record's bundle verify with `lpi-verify`
5. negative      a dropped row is held `INCOMPLETE`, missing totals are held `UNPROVABLE`,
                 a close the source does not confirm (unknown period, open period, wrong
                 epoch) fails before a record is read, and one flipped byte in the landing
                 fails `lpi-verify`, naming the batch
6. clean_verify  `lpi-verify` checks the bundle again with sockets and processes refused

Every line a step prints goes to the console and to ``out/gates/L01-gate.log``
(``Get-Content -Wait -Tail 30 out/gates/L01-gate.log``). The result goes to
``out/gates/L01-report.json``. Commands run as list argv from the repo root, never through a
shell. The slice steps run this module's own driver commands in a fresh process; each prints
one ``GATE-SUMMARY`` line of JSON that its step checks. Summaries carry counts, states and
hashes only, never a record.

Usage: ``python -m tools.gates.l01 gate [--phase 1|all]`` (``make gate-L01 PHASE=1``).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Final, TextIO

from tools.gates.l00 import (
    Check,
    Number,
    Outcome,
    StepResult,
    check_stack,
    step_result,
    utf8_console,
)
from tools.gates.l00 import RealSteps as L00Steps

ROOT: Final = Path(__file__).resolve().parents[2]
OUT: Final = Path("out/gates")
REPORT: Final = OUT / "L01-report.json"
LOG: Final = OUT / "L01-gate.log"
WORK: Final = OUT / "l01"
COVERAGE: Final = OUT / "L01-coverage.json"
L01_COMPOSE: Final = Path("infra/compose/docker-compose.l01.yml")
SLICE_SEED: Final = 7
SLICE_LINES: Final = 20_000
NEGATIVE_LINES: Final = 2_000
SUMMARY_TAG: Final = "GATE-SUMMARY "
PHASES: Final[Mapping[int, tuple[str, ...]]] = {
    1: ("images", "stack", "check", "conformance", "slice", "negative", "clean_verify"),
}
PLANNED_PHASES: Final = range(1, 7)
STEP_NAMES: Final = tuple(dict.fromkeys(n for steps in PHASES.values() for n in steps))
_HEX64: Final = re.compile(r"[0-9a-f]{64}")
_NS_PER_MS: Final = 1_000_000

REPORT_SCHEMA: Final[dict[str, object]] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["schema_version", "gate", "phases", "head", "result", "failed_step", "steps"],
    "properties": {
        "schema_version": {"const": "gate-report.v1"},
        "gate": {"const": "L01"},
        "phases": {
            "type": "array",
            "minItems": 1,
            "items": {"type": "integer", "minimum": 1, "maximum": 6},
        },
        "head": {"type": "string"},
        "result": {"enum": ["PASS", "FAIL"]},
        "failed_step": {"enum": [*STEP_NAMES, None]},
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "name",
                    "command",
                    "exit_code",
                    "elapsed_ms",
                    "passed",
                    "numbers",
                    "detail",
                ],
                "properties": {
                    "name": {"enum": list(STEP_NAMES)},
                    "command": {"type": "array", "items": {"type": "string"}},
                    "exit_code": {"type": "integer"},
                    "elapsed_ms": {"type": "integer", "minimum": 0},
                    "passed": {"type": "boolean"},
                    "numbers": {
                        "type": "object",
                        "additionalProperties": {"type": ["integer", "string"]},
                    },
                    "detail": {"type": "string"},
                },
            },
        },
    },
}


# ---------------------------------------------------------------- pure checks


def steps_for(phase: str) -> tuple[list[int], tuple[str, ...]]:
    """The phases a ``--phase`` value names and their steps, each step once, in order.

    ``all`` is every phase built so far. A planned phase with no gate yet raises ``KeyError``.
    """
    phases = sorted(PHASES) if phase == "all" else [int(phase)]
    missing = [p for p in phases if p not in PHASES]
    if missing:
        raise KeyError(missing[0])
    names = tuple(dict.fromkeys(n for p in phases for n in PHASES[p]))
    return phases, names


def check_images(refs: Sequence[str], inspect: Callable[[Sequence[str]], Outcome]) -> Check:
    missing = [ref for ref in refs if inspect(["docker", "image", "inspect", ref]).exit_code]
    if missing:
        return Check(False, f"missing images, run `make pull-L01`: {', '.join(missing)}")
    return Check(True, numbers={"images": len(refs)})


def check_commands(outcome: Outcome, what: str) -> Check:
    if outcome.exit_code:
        return Check(False, f"{what} exited {outcome.exit_code}")
    return Check(True)


def summary(output: str) -> dict[str, object] | None:
    """The last ``GATE-SUMMARY`` line a driver printed, or None."""
    found = None
    for line in output.splitlines():
        if line.startswith(SUMMARY_TAG):
            found = line[len(SUMMARY_TAG) :]
    if found is None:
        return None
    try:
        value = json.loads(found)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _no_summary(outcome: Outcome) -> Check:
    return Check(False, f"no summary line (exit {outcome.exit_code})")


def check_conformance(outcome: Outcome) -> Check:
    found = summary(outcome.output)
    if found is None:
        return _no_summary(outcome)
    records = found.get("records")
    if outcome.exit_code or found.get("conformance") != "PASS" or not isinstance(records, dict):
        return Check(False, f"the connector is not conformant: {found.get('reason', '?')}")
    counts = {str(k): int(v) for k, v in sorted(records.items())}
    numbers: dict[str, Number] = {f"records_{k}": v for k, v in counts.items()}
    if sum(counts.values()) != SLICE_LINES:
        return Check(False, f"the connector read {sum(counts.values())} records", numbers)
    return Check(True, numbers=numbers)


def _run_numbers(found: Mapping[str, object], prefix: str = "") -> dict[str, Number]:
    numbers: dict[str, Number] = {}
    for key in ("state", "completeness", "records", "manifest_sha256", "reason"):
        value = found.get(key)
        if isinstance(value, int | str) and not isinstance(value, bool) and value != "":
            numbers[prefix + key] = value
    return numbers


def check_slice(outcome: Outcome) -> Check:
    found = summary(outcome.output)
    if found is None:
        return _no_summary(outcome)
    numbers = _run_numbers(found)
    numbers["batch_verdict"] = str(found.get("batch_verdict"))
    numbers["record_verdict"] = str(found.get("record_verdict"))
    expected = {"state": "SEALED", "completeness": "COMPLETE", "records": SLICE_LINES}
    problems = [
        f"{key} {numbers.get(key)!r}, not {value!r}"
        for key, value in expected.items()
        if numbers.get(key) != value
    ]
    if not _HEX64.fullmatch(str(found.get("manifest_sha256"))):
        problems.append("no manifest digest")
    for kind in ("batch", "record"):
        if found.get(f"{kind}_verdict") != "VERIFIED" or found.get(f"{kind}_exit") != 0:
            problems.append(f"lpi-verify {kind}: {found.get(f'{kind}_verdict')}")
    if outcome.exit_code:
        problems.append(f"the driver exited {outcome.exit_code}")
    if problems:
        return Check(False, "; ".join(problems), numbers)
    return Check(True, numbers=numbers)


_NEGATIVE: Final = {
    "drop_row": ("HELD", "INCOMPLETE"),
    "no_totals": ("HELD", "UNPROVABLE"),
}
_UNCONFIRMED: Final = ("unknown_period", "open_period", "wrong_epoch")


def check_negative(outcome: Outcome) -> Check:
    found = summary(outcome.output)
    if found is None:
        return _no_summary(outcome)
    numbers: dict[str, Number] = {}
    problems: list[str] = []
    for case, (state, completeness) in _NEGATIVE.items():
        run = found.get(case)
        run = run if isinstance(run, dict) else {}
        numbers |= _run_numbers(run, f"{case}_")
        if (run.get("state"), run.get("completeness")) != (state, completeness):
            problems.append(f"{case}: {run.get('state')}/{run.get('completeness')}")
    for case in _UNCONFIRMED:
        run = found.get(case)
        run = run if isinstance(run, dict) else {}
        numbers |= _run_numbers(run, f"{case}_")
        ended = (run.get("state"), run.get("reason"), run.get("records"))
        if ended != ("FAILED", "CLOSE_NOT_CONFIRMED", 0):
            problems.append(f"{case}: {run.get('state')}/{run.get('reason')}")
    flipped = found.get("flipped_byte")
    flipped = flipped if isinstance(flipped, dict) else {}
    numbers["flipped_byte_verdict"] = str(flipped.get("verdict"))
    numbers["flipped_byte_reason"] = str(flipped.get("reason"))
    named = flipped.get("batch_named") is True
    if (flipped.get("exit"), flipped.get("verdict")) != (1, "FAILED") or not named:
        problems.append(f"flipped byte: {flipped.get('verdict')}, batch named {named}")
    if outcome.exit_code:
        problems.append(f"the driver exited {outcome.exit_code}")
    if problems:
        return Check(False, "; ".join(problems), numbers)
    return Check(True, numbers=numbers)


def check_clean_verify(outcome: Outcome, notice: str) -> Check:
    lines = [line for line in outcome.output.splitlines() if line.startswith("{")]
    try:
        verdict = json.loads(lines[-1]).get("verdict") if lines else None
    except json.JSONDecodeError:
        verdict = None
    numbers: dict[str, Number] = {"verdict": str(verdict)}
    if notice.strip() not in outcome.output:
        return Check(False, "the offline hook was not installed", numbers)
    if outcome.exit_code or verdict != "VERIFIED":
        return Check(False, f"lpi-verify offline: {verdict} (exit {outcome.exit_code})", numbers)
    return Check(True, numbers=numbers)


def run_gate(
    step: Callable[[str], StepResult],
    report_path: Path,
    *,
    head: str,
    phases: Sequence[int],
    names: Sequence[str],
) -> int:
    """Run the steps in order, stop at the first failure, write the report."""
    results: list[StepResult] = []
    for name in names:
        result = step(name)
        results.append(result)
        if not result.passed:
            break
    failed = next((r.name for r in results if not r.passed), None)
    report = {
        "schema_version": "gate-report.v1",
        "gate": "L01",
        "phases": list(phases),
        "head": head,
        "result": "FAIL" if failed else "PASS",
        "failed_step": failed,
        "steps": [asdict(r) for r in results],
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", "utf-8")
    return 1 if failed else 0


def flip_one_byte(landing: Path) -> Path:
    """Flip the last byte of the first stored object of a copied landing; return its path."""
    victim = min(p for p in (landing / "objects").rglob("*") if p.is_file())
    data = bytearray(victim.read_bytes())
    data[-1] ^= 0x01
    victim.write_bytes(bytes(data))
    return victim


# ---------------------------------------------------------------- the real steps


_UV: Final = ("uv", "run", "--frozen")
_SELF: Final = (*_UV, "python", "-m", "tools.gates.l01")


class RealSteps(L00Steps):  # pragma: no cover - drives the real tools; run by `make gate-L01`
    def __call__(self, name: str) -> StepResult:
        self.say(f"\n=== gate-L01 {name}\n")
        method: Callable[[], StepResult] = getattr(self, f"step_{name}")
        result = method()
        verdict = "PASS" if result.passed else f"FAIL: {result.detail}"
        seconds = f"{result.elapsed_ms // 1000}.{result.elapsed_ms % 1000:03d} s"
        self.say(f"=== {name}: {verdict} ({seconds}) {result.numbers}\n")
        return result

    def _sequence(
        self, name: str, commands: Sequence[list[str]], check: Callable[[Outcome], Check]
    ) -> StepResult:
        """Run commands in order, stopping at the first that fails; check what they printed."""
        outputs: list[str] = []
        elapsed = 0
        code = 0
        for argv in commands:
            self.say(f"$ {' '.join(argv)}\n")
            outcome = self.execute(argv)
            outputs.append(outcome.output)
            elapsed += outcome.elapsed_ms
            code = outcome.exit_code
            if code:
                break
        combined = Outcome(code, "".join(outputs), elapsed)
        return step_result(name, commands[0], combined, check(combined))

    def step_images(self) -> StepResult:
        from tools import check_compose  # noqa: PLC0415

        refs = [
            *check_compose.pinned_images(ROOT / check_compose.COMPOSE_FILE),
            *check_compose.pinned_images(ROOT / L01_COMPOSE),
        ]
        started = time.monotonic_ns()
        found = check_images(refs, lambda argv: self.execute(argv, echo=False))
        elapsed = (time.monotonic_ns() - started) // _NS_PER_MS
        command = ["docker", "image", "inspect", f"<{len(refs)} pinned images>"]
        return StepResult(
            "images", command, 0 if found.passed else 1, elapsed, found.passed,
            found.numbers, found.detail,
        )  # fmt: skip

    def step_stack(self) -> StepResult:
        up = [*_UV, "python", "-m", "tools.stack", "--file", L01_COMPOSE.as_posix(), "up"]
        migrate = [*_UV, "python", "-m", "ledgerproof.ingestion.store.migrate"]
        return self._sequence("stack", [[*up, "--timeout", "180"], migrate], check_stack)

    def step_check(self) -> StepResult:
        tests = [
            *_UV, "pytest", "services/ingestion", "services/workflows", "-m", "not slow",
            "-q", "-p", "no:cacheprovider", "--cov", f"--cov-report=json:{COVERAGE.as_posix()}",
        ]  # fmt: skip
        gate = [*_UV, "python", "-m", "tools.coverage_gate", "--report", COVERAGE.as_posix()]
        commands = [["make", "check"], tests, [*gate, "--stack-only"]]
        return self._sequence("check", commands, lambda o: check_commands(o, "the checks"))

    def step_conformance(self) -> StepResult:
        return self._sequence("conformance", [[*_SELF, "conformance"]], check_conformance)

    def step_slice(self) -> StepResult:
        argv = [*_SELF, "slice", "--out", (WORK / "slice").as_posix()]
        return self._sequence("slice", [argv], check_slice)

    def step_negative(self) -> StepResult:
        argv = [
            *_SELF, "negative", "--slice", (WORK / "slice").as_posix(),
            "--out", (WORK / "negative").as_posix(),
        ]  # fmt: skip
        return self._sequence("negative", [argv], check_negative)

    def step_clean_verify(self) -> StepResult:
        from tools.gates.l01_offline import OFFLINE_NOTICE  # noqa: PLC0415

        found = json.loads((ROOT / WORK / "slice" / "summary.json").read_text("utf-8"))
        argv = [
            *_UV, "python", "-I", "tools/gates/l01_offline.py", "record", str(found["bundle"]),
            "--trust-key", str(found["trusted_key"]), "--allow-dev-key",
        ]  # fmt: skip
        return self._sequence(
            "clean_verify", [argv], lambda o: check_clean_verify(o, OFFLINE_NOTICE)
        )


def _head() -> str:  # pragma: no cover - needs git
    import subprocess  # noqa: PLC0415

    found = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    return found.stdout.strip() or "unknown"


def gate(phase: str) -> int:  # pragma: no cover - the real gate; its logic is tested via run_gate
    utf8_console(sys.stdout)
    try:
        phases, names = steps_for(phase)
    except KeyError as missing:
        sys.stderr.write(f"gate-L01: phase {missing.args[0]} has no gate yet (plan P6)\n")
        return 2
    (ROOT / OUT).mkdir(parents=True, exist_ok=True)
    with (ROOT / LOG).open("w", encoding="utf-8", newline="\n") as log:
        steps = RealSteps(log)
        code = run_gate(steps, ROOT / REPORT, head=_head(), phases=phases, names=names)
        steps.say(f"\ngate-L01: {'PASS' if code == 0 else 'FAIL'} (report: {REPORT.as_posix()})\n")
    return code


def parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tools.gates.l01")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("gate", help="run the gate and write out/gates/L01-report.json")
    run.add_argument("--phase", default="all", choices=["all", *map(str, PLANNED_PHASES)])
    commands.add_parser("conformance", help="driver: the connector checks on the simulated bank")
    sliced = commands.add_parser("slice", help="driver: one durable run, exported and verified")
    sliced.add_argument("--out", type=Path, required=True)
    negative = commands.add_parser("negative", help="driver: the runs and the landing that fail")
    negative.add_argument("--slice", type=Path, required=True)
    negative.add_argument("--out", type=Path, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover - dispatches to the drivers
    args = parser().parse_args(argv)
    if args.command == "gate":
        return gate(args.phase)
    from tools.gates import l01_drive  # noqa: PLC0415 - the drivers need the L01 stack

    if args.command == "conformance":
        return l01_drive.conformance(sys.stdout)
    if args.command == "slice":
        return l01_drive.slice_run(args.out, sys.stdout)
    return l01_drive.negative(args.slice, args.out, sys.stdout)


def write_summary(stream: TextIO, value: Mapping[str, object]) -> None:
    stream.write(SUMMARY_TAG + json.dumps(value, sort_keys=True) + "\n")
    stream.flush()


def copy_landing(source: Path, target: Path) -> Path:
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target)
    return target


if __name__ == "__main__":
    raise SystemExit(main())
