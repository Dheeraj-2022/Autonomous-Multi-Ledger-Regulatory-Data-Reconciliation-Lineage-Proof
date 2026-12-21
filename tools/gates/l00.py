"""gate-L00: the Layer 0 exit gate (plan Task 16, section 8, amendment A6).

Steps run in order, and the gate stops at the first failure:

0. images           every pinned image is present locally (else: run `make pull`)
1. stack            `tools.stack up --timeout 180`: healthy within 180 s
2. check            `make check`: lint, typecheck, unit, property, integration, coverage
3. generate         `lp-chaos generate --seed 42 --rows 100000 --force`, within 60 s
4. verify           `lp-verify`: recall 100 %, 0 missing, 0 extra, 0 mismatched
5. determinism      a second generate into a sibling dir gives the same tree_sha256
6. golden_validate  `lp-golden validate`: 100 records, 12/12 sub-types, OK
7. golden_rebuild   `lp-golden build` is byte-equal to evals/golden/v1, and its
                    dataset_sha256 equals source_run.json's

Every line a step prints goes to the console and to ``out/gates/L00-gate.log``, so a
long run can be watched (``Get-Content -Wait -Tail 30 out/gates/L00-gate.log``). The
result goes to ``out/gates/L00-report.json``. Commands are run as list argv from the
repo root, never through a shell: the repo path contains spaces and ``&``.

Usage: ``python -m tools.gates.l00`` (``make gate-L00``).
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Final, TextIO

from ledgerproof.testing.chaos_generator.treehash import tree_sha256
from tools import check_compose

ROOT: Final = Path(__file__).resolve().parents[2]
OUT: Final = Path("out/gates")
REPORT: Final = OUT / "L00-report.json"
LOG: Final = OUT / "L00-gate.log"
DATASET: Final = "out/chaos/seed-42-rows-100000"
SIBLING: Final = "out/chaos/seed-42-rows-100000-again"
GOLDEN: Final = "evals/golden/v1"
REBUILT: Final = "out/gates/golden-rebuild"
GOLDEN_FILES: Final = ("golden.jsonl", "golden.schema.json", "source_run.json")
GENERATE_BUDGET_MS: Final = 60_000
GOLDEN_RECORDS: Final = 100
STEP_NAMES: Final = (
    "images",
    "stack",
    "check",
    "generate",
    "verify",
    "determinism",
    "golden_validate",
    "golden_rebuild",
)
_NS_PER_MS: Final = 1_000_000

Number = int | str

REPORT_SCHEMA: Final[dict[str, object]] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["schema_version", "gate", "head", "result", "failed_step", "steps"],
    "properties": {
        "schema_version": {"const": "gate-report.v1"},
        "gate": {"const": "L00"},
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


@dataclass(frozen=True, slots=True)
class Outcome:
    """What one command did: exit code, everything it printed, wall time in ms."""

    exit_code: int
    output: str
    elapsed_ms: int


@dataclass(frozen=True, slots=True)
class Check:
    passed: bool
    detail: str = ""
    numbers: dict[str, Number] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class StepResult:
    name: str
    command: list[str]
    exit_code: int
    elapsed_ms: int
    passed: bool
    numbers: dict[str, Number]
    detail: str


# ---------------------------------------------------------------- pure checks


def _seconds(ms: int) -> str:
    return f"{ms // 1000}.{ms % 1000:03d} s"


def check_images(refs: Sequence[str], inspect: Callable[[Sequence[str]], Outcome]) -> Check:
    """A6 step 0: every pinned image must already be present."""
    missing = [ref for ref in refs if inspect(["docker", "image", "inspect", ref]).exit_code]
    if missing:
        return Check(False, f"missing images, run `make pull`: {', '.join(missing)}")
    return Check(True, numbers={"images": len(refs)})


def check_stack(outcome: Outcome) -> Check:
    found = re.search(r"stack healthy in ([0-9.]+)s", outcome.output)
    if outcome.exit_code or found is None:
        return Check(False, "the stack did not become healthy within 180 s")
    return Check(True, numbers={"healthy_s": found.group(1)})


def check_generate(outcome: Outcome) -> Check:
    numbers: dict[str, Number] = {"elapsed_ms": outcome.elapsed_ms}
    if outcome.exit_code:
        return Check(False, f"lp-chaos exited {outcome.exit_code}", numbers)
    if outcome.elapsed_ms > GENERATE_BUDGET_MS:
        detail = f"{_seconds(outcome.elapsed_ms)} > {GENERATE_BUDGET_MS // 1000} s"
        return Check(False, detail, numbers)
    return Check(True, numbers=numbers)


_VERIFY_LINE: Final = re.compile(
    r"recall ([0-9.]+) %, missing (\d+), extra (\d+), mismatched (\d+)"
)


def check_verify(outcome: Outcome) -> Check:
    found = _VERIFY_LINE.search(outcome.output)
    if found is None:
        return Check(False, "lp-verify printed no summary line")
    numbers: dict[str, Number] = {
        "recall": found.group(1),
        "missing": int(found.group(2)),
        "extra": int(found.group(3)),
        "mismatched": int(found.group(4)),
    }
    exact = numbers["recall"] == "100.0" and numbers["missing"] == numbers["extra"] == 0
    exact = exact and numbers["mismatched"] == 0
    if outcome.exit_code or not exact:
        return Check(False, "the oracle does not find exactly the manifest", numbers)
    return Check(True, numbers=numbers)


def check_golden_validate(outcome: Outcome) -> Check:
    found = re.search(r"(\d+) records, (\d+)/12 sub-types", outcome.output)
    numbers: dict[str, Number] = {}
    if found is not None:
        numbers = {"records": int(found.group(1)), "subtypes": int(found.group(2))}
    ok = numbers == {"records": GOLDEN_RECORDS, "subtypes": 12}
    if outcome.exit_code or not ok or not outcome.output.rstrip().endswith("OK"):
        return Check(False, "golden v1 does not validate", numbers)
    return Check(True, numbers=numbers)


def check_make(outcome: Outcome) -> Check:
    if outcome.exit_code:
        return Check(False, f"make check exited {outcome.exit_code}")
    return Check(True)


def check_determinism(outcome: Outcome, first: str, second: str) -> Check:
    """Step 5: the second generate exited 0 and its tree hash equals the first's."""
    if outcome.exit_code:
        return Check(False, f"lp-chaos exited {outcome.exit_code}")
    numbers: dict[str, Number] = {"tree_sha256": first, "again_tree_sha256": second}
    if first != second:
        return Check(False, "the two runs differ", numbers)
    return Check(True, numbers=numbers)


def step_result(name: str, argv: list[str], outcome: Outcome, found: Check) -> StepResult:
    """The report row. ``detail`` explains a failure, so a passing step carries none."""
    return StepResult(
        name, argv, outcome.exit_code, outcome.elapsed_ms, found.passed, found.numbers,
        "" if found.passed else found.detail,
    )  # fmt: skip


def same_files(left: Path, right: Path, names: Sequence[str]) -> list[str]:
    """Names whose bytes differ, or that are missing on either side."""
    return [
        name
        for name in names
        if not ((left / name).is_file() and (right / name).is_file())
        or (left / name).read_bytes() != (right / name).read_bytes()
    ]


def utf8_console(stream: TextIO) -> None:
    """Re-encode ``stream`` as UTF-8: a redirected Windows stdout is cp1252, and tools
    such as import-linter print box-drawing characters it cannot encode."""
    if isinstance(stream, io.TextIOWrapper):
        stream.reconfigure(encoding="utf-8", errors="replace")


# ---------------------------------------------------------------- the gate


def dataset_sha(path: Path) -> str:
    data = json.loads(path.read_text("utf-8"))
    value = data["run"]["dataset_sha256"] if "run" in data else data["dataset_sha256"]
    return str(value)


def run_gate(step: Callable[[str], StepResult], report_path: Path, *, head: str) -> int:
    """Run the steps in order, stop at the first failure, write the report."""
    results: list[StepResult] = []
    for name in STEP_NAMES:
        result = step(name)
        results.append(result)
        if not result.passed:
            break
    failed = next((r.name for r in results if not r.passed), None)
    report = {
        "schema_version": "gate-report.v1",
        "gate": "L00",
        "head": head,
        "result": "FAIL" if failed else "PASS",
        "failed_step": failed,
        "steps": [asdict(r) for r in results],
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", "utf-8")
    return 1 if failed else 0


class RealSteps:  # pragma: no cover - drives the real tools; run by `make gate-L00`
    """Runs each step's commands from the repo root, echoing output to console and log."""

    def __init__(self, log: TextIO) -> None:
        self.log = log

    def say(self, text: str) -> None:
        sys.stdout.write(text)
        sys.stdout.flush()
        self.log.write(text)
        self.log.flush()

    def execute(self, argv: Sequence[str], *, echo: bool = True) -> Outcome:
        resolved = [shutil.which(argv[0]) or argv[0], *argv[1:]]
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        started = time.monotonic_ns()
        lines: list[str] = []
        with subprocess.Popen(
            resolved,
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        ) as process:
            assert process.stdout is not None  # noqa: S101 -- PIPE was requested
            for line in process.stdout:
                lines.append(line)
                if echo:
                    self.say(line)
        elapsed = (time.monotonic_ns() - started) // _NS_PER_MS
        return Outcome(process.returncode, "".join(lines), elapsed)

    def __call__(self, name: str) -> StepResult:
        number = STEP_NAMES.index(name)
        self.say(f"\n=== gate-L00 [{number}/{len(STEP_NAMES) - 1}] {name}\n")
        method: Callable[[], StepResult] = getattr(self, f"step_{name}")
        result = method()
        verdict = "PASS" if result.passed else f"FAIL: {result.detail}"
        self.say(f"=== {name}: {verdict} ({_seconds(result.elapsed_ms)}) {result.numbers}\n")
        return result

    def _run(self, name: str, argv: list[str], check: Callable[[Outcome], Check]) -> StepResult:
        self.say(f"$ {' '.join(argv)}\n")
        outcome = self.execute(argv)
        return step_result(name, argv, outcome, check(outcome))

    def step_images(self) -> StepResult:
        refs = check_compose.pinned_images(ROOT / check_compose.COMPOSE_FILE)
        started = time.monotonic_ns()
        found = check_images(refs, lambda argv: self.execute(argv, echo=False))
        elapsed = (time.monotonic_ns() - started) // _NS_PER_MS
        command = ["docker", "image", "inspect", f"<{len(refs)} pinned images>"]
        return StepResult(
            "images", command, 0 if found.passed else 1, elapsed, found.passed,
            found.numbers, found.detail,
        )  # fmt: skip

    def step_stack(self) -> StepResult:
        argv = ["uv", "run", "--frozen", "python", "-m", "tools.stack", "up", "--timeout", "180"]
        return self._run("stack", argv, check_stack)

    def step_check(self) -> StepResult:
        return self._run("check", ["make", "check"], check_make)

    def _generate(self, out: str) -> list[str]:
        return ["lp-chaos", "generate", "--seed", "42", "--rows", "100000", "--force", "--out", out]

    def step_generate(self) -> StepResult:
        return self._run("generate", self._generate(DATASET), check_generate)

    def step_verify(self) -> StepResult:
        return self._run("verify", ["lp-verify", "--dataset", DATASET], check_verify)

    def step_determinism(self) -> StepResult:
        def same(outcome: Outcome) -> Check:
            if outcome.exit_code:
                return check_determinism(outcome, "", "")
            first = tree_sha256(ROOT / DATASET, lambda _: True)
            second = tree_sha256(ROOT / SIBLING, lambda _: True)
            return check_determinism(outcome, first, second)

        return self._run("determinism", self._generate(SIBLING), same)

    def step_golden_validate(self) -> StepResult:
        argv = ["lp-golden", "validate", f"{GOLDEN}/golden.jsonl"]
        return self._run("golden_validate", argv, check_golden_validate)

    def step_golden_rebuild(self) -> StepResult:
        def equal(outcome: Outcome) -> Check:
            if outcome.exit_code:
                return Check(False, f"lp-golden build exited {outcome.exit_code}")
            differ = same_files(ROOT / GOLDEN, ROOT / REBUILT, GOLDEN_FILES)
            dataset = dataset_sha(ROOT / DATASET / "run.json")
            source = dataset_sha(ROOT / GOLDEN / "source_run.json")
            numbers: dict[str, Number] = {"dataset_sha256": dataset, "differing_files": len(differ)}
            if differ:
                return Check(False, f"rebuilt files differ: {', '.join(differ)}", numbers)
            if dataset != source:
                return Check(False, "dataset_sha256 differs from source_run.json", numbers)
            return Check(True, numbers=numbers)

        argv = ["lp-golden", "build", "--dataset", DATASET, "--out", REBUILT]
        return self._run("golden_rebuild", argv, equal)


def _head() -> str:  # pragma: no cover - needs git
    found = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    return found.stdout.strip() or "unknown"


def main() -> int:  # pragma: no cover - the real gate; its logic is tested via run_gate
    utf8_console(sys.stdout)
    (ROOT / OUT).mkdir(parents=True, exist_ok=True)
    with (ROOT / LOG).open("w", encoding="utf-8", newline="\n") as log:
        steps = RealSteps(log)
        code = run_gate(steps, ROOT / REPORT, head=_head())
        steps.say(f"\ngate-L00: {'PASS' if code == 0 else 'FAIL'} (report: {REPORT.as_posix()})\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
