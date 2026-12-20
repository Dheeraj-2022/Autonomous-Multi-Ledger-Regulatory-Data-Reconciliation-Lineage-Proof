"""Parse docs/STATUS.md. Strict: a changed layout is ``artifact_malformed``, never a guess."""

from __future__ import annotations

import re
from typing import Final

from ledgerproof.api.errors import ArtifactMalformedError
from ledgerproof.api.models.status import GateStep, KnownGap, StatusReport, StepState

GATE_HEADER: Final = "| Gate step | Criterion | Result | How it was proven |"
_LAYER_ROW: Final = re.compile(r"^\| L00 \| [^|]+\| \*\*(?P<state>[^*]+)\*\* \|", re.MULTILINE)
_STEP_CELL: Final = re.compile(r"^(?P<index>[0-9]+) (?P<name>.+)$")
_STATES: Final[tuple[tuple[str, StepState], ...]] = (
    ("**pass", "passed"),
    ("**partial", "partial"),
    ("**not run", "not-run"),
)
_GAP_START: Final = re.compile(r"^(?P<n>[0-9]+)\. (?P<rest>.*)$")
_GAP_TITLE: Final = re.compile(r"^\*\*(?P<title>.+?)\*\*\s*(?P<body>.*)$", re.DOTALL)


def _malformed(what: str) -> ArtifactMalformedError:
    return ArtifactMalformedError(f"docs/STATUS.md: {what}")


def step_state(result: str) -> StepState:
    lowered = result.lower()
    for prefix, state in _STATES:
        if lowered.startswith(prefix):
            return state
    return "unrecognized"


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _section(lines: list[str], heading_prefix: str) -> tuple[str, list[str]] | None:
    for i, line in enumerate(lines):
        if line.startswith(heading_prefix):
            body: list[str] = []
            for nxt in lines[i + 1 :]:
                if nxt.startswith("## "):
                    break
                body.append(nxt)
            return line.removeprefix("## ").strip(), body
    return None


def _steps(body: list[str]) -> tuple[GateStep, ...]:
    try:
        start = body.index(GATE_HEADER)
    except ValueError:
        raise _malformed(f"gate table header {GATE_HEADER!r} not found") from None
    steps: list[GateStep] = []
    for line in body[start + 2 :]:
        if not line.startswith("|"):
            break
        cells = _cells(line)
        if len(cells) != 4:  # noqa: PLR2004 (the table's four columns)
            raise _malformed(f"gate row has {len(cells)} cells, expected 4: {line!r}")
        head = _STEP_CELL.match(cells[0])
        if head is None:
            raise _malformed(f"gate step cell {cells[0]!r} is not '<n> <name>'")
        steps.append(
            GateStep(
                index=int(head["index"]),
                name=head["name"],
                criterion=cells[1],
                result_text=cells[2],
                state=step_state(cells[2]),
                proof=cells[3],
            )
        )
    if not steps:
        raise _malformed("gate table has no rows")
    return tuple(steps)


def _gaps(lines: list[str]) -> tuple[KnownGap, ...]:
    found = _section(lines, "## Known gaps")
    if found is None:
        return ()
    items: list[tuple[int, list[str]]] = []
    for line in found[1]:
        start = _GAP_START.match(line)
        if start is not None:
            items.append((int(start["n"]), [start["rest"]]))
        elif items:
            items[-1][1].append(line)
    gaps: list[KnownGap] = []
    for number, parts in items:
        text = "\n".join(parts).strip()
        titled = _GAP_TITLE.match(text)
        title, body = (titled["title"], titled["body"]) if titled else (text, "")
        gaps.append(KnownGap(number=number, title=" ".join(title.split()), text=body.strip()))
    return tuple(gaps)


def _to_close(text: str) -> str | None:
    found = re.search(r"\*\*To close L00:\*\*(?P<body>.+?)(?:\n\n|\Z)", text, re.DOTALL)
    return " ".join(found["body"].split()) if found else None


def parse_status(text: str) -> StatusReport:
    layer = _LAYER_ROW.search(text)
    if layer is None:
        raise _malformed("no '| L00 | ... | **state** |' row in the layer table")
    layer_state = layer["state"].strip()
    lines = text.splitlines()
    evidence = _section(lines, "## L00 exit gate")
    if evidence is None:
        raise _malformed("no '## L00 exit gate' section")
    heading, body = evidence
    context = re.search(r"\(([^()]+)\)\s*$", heading)
    steps = _steps(body)
    counts: dict[StepState, int] = {"passed": 0, "partial": 0, "not-run": 0, "unrecognized": 0}
    for step in steps:
        counts[step.state] += 1
    return StatusReport(
        layer="L00",
        layer_state=layer_state,
        exit_gate="pending" if "pending" in layer_state.lower() else "unrecognized",
        evidence_heading=heading,
        evidence_context=context[1] if context else None,
        steps=steps,
        counts=counts,
        to_close=_to_close(text),
        known_gaps=_gaps(lines),
    )
