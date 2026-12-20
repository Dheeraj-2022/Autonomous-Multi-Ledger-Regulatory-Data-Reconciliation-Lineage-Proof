"""Parse the local gate log (out/gates/L00-gate.log) and report (L00-report.json).

These are local, unreviewed artifacts. They are reported as found and compared with
docs/STATUS.md, which stays authoritative.
"""

from __future__ import annotations

import re
from typing import Final, Literal

from pydantic import ValidationError

from ledgerproof.api.errors import ArtifactMalformedError
from ledgerproof.api.models.status import GateReport, LocalGateLog, LogStep, StatusReport

_STARTED: Final = re.compile(r"^=== gate-L00 \[(?P<i>[0-9]+)/[0-9]+\] (?P<name>[a-z_]+)$")
_FINISHED: Final = re.compile(
    r"^=== (?P<name>[a-z_]+): (?P<verdict>PASS|FAIL) \((?P<s>[0-9]+(\.[0-9]+)?) s\)\s*(?P<n>.*)$"
)
_TAIL: Final = 12
NOTE: Final = (
    "Local run log under git-ignored out/gates/. It is not reviewed evidence: "
    "docs/STATUS.md is the authority on gate state."
)


def parse_log(text: str) -> tuple[tuple[LogStep, ...], str | None, tuple[str, ...]]:
    """Steps in start order with their outcome, the final verdict line, and the tail."""
    order: list[tuple[int, str]] = []
    done: dict[str, tuple[str, str, str]] = {}
    final: str | None = None
    lines = [ln.rstrip() for ln in text.splitlines()]
    for line in lines:
        if (started := _STARTED.match(line)) is not None:
            order.append((int(started["i"]), started["name"]))
        elif (finished := _FINISHED.match(line)) is not None:
            done[finished["name"]] = (finished["verdict"], finished["s"], finished["n"].strip())
        elif line.startswith("gate-L00: "):
            final = line
    steps: list[LogStep] = []
    for index, name in order:
        if name in done:
            verdict, seconds, numbers = done[name]
            outcome: Literal["PASS", "FAIL"] = "PASS" if verdict == "PASS" else "FAIL"
            steps.append(
                LogStep(
                    index=index,
                    name=name,
                    outcome=outcome,
                    seconds=seconds,
                    numbers_text=numbers or None,
                )
            )
        else:
            steps.append(
                LogStep(
                    index=index, name=name, outcome="no-result", seconds=None, numbers_text=None
                )
            )
    tail = tuple(ln for ln in lines if ln.strip())[-_TAIL:]
    return tuple(steps), final, tail


def parse_report(value: object) -> GateReport:
    try:
        return GateReport.model_validate(value)
    except ValidationError as exc:
        msg = "out/gates/L00-report.json breaks gate-report.v1"
        raise ArtifactMalformedError(msg, str(exc)) from exc


def disagreements(steps: tuple[LogStep, ...], status: StatusReport) -> tuple[str, ...]:
    by_index = {s.index: s for s in status.steps}
    found: list[str] = []
    for step in steps:
        documented = by_index.get(step.index)
        if documented is None or step.outcome == "no-result":
            continue
        log_passed = step.outcome == "PASS"
        if log_passed != (documented.state == "passed"):
            found.append(
                f"Step {step.index} {step.name}: the local log says {step.outcome} "
                f"({step.seconds} s); docs/STATUS.md says {documented.state}. "
                "STATUS.md is authoritative."
            )
    return tuple(found)


def build(
    log_text: str | None, report: GateReport | None, report_present: bool, status: StatusReport
) -> LocalGateLog:
    if log_text is None:
        steps: tuple[LogStep, ...] = ()
        final: str | None = None
        tail: tuple[str, ...] = ()
    else:
        steps, final, tail = parse_log(log_text)
    return LocalGateLog(
        log_present=log_text is not None,
        report_present=report_present,
        complete=final is not None,
        steps=steps,
        final_line=final,
        tail=tail,
        report=report,
        status_disagreements=disagreements(steps, status),
        note=NOTE,
    )
