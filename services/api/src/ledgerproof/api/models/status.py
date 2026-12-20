"""L00 status (docs/STATUS.md), the local gate log, and committed configs."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ledgerproof.api.models.common import DecimalString, Frozen, Meta, Sha256Hex

StepState = Literal["passed", "partial", "not-run", "unrecognized"]


class GateStep(Frozen):
    index: int
    name: str
    criterion: str
    result_text: str = Field(description="The STATUS.md result cell, verbatim (markdown).")
    state: StepState = Field(
        description="From the cell's bold prefix only: **PASS**, **partial**, **not run**. "
        "Anything else is 'unrecognized', never 'passed'."
    )
    proof: str


class KnownGap(Frozen):
    number: int
    title: str
    text: str


class StatusReport(Frozen):
    layer: Literal["L00"]
    layer_state: str
    exit_gate: Literal["pending", "unrecognized"] = Field(
        description="'pending' while STATUS.md says so. This API never reports the gate passed."
    )
    evidence_heading: str
    evidence_context: str | None = Field(description="Where and when the evidence was taken.")
    steps: tuple[GateStep, ...]
    counts: dict[StepState, int]
    to_close: str | None
    known_gaps: tuple[KnownGap, ...]


class StatusResponse(Frozen):
    meta: Meta
    data: StatusReport


class LogStep(Frozen):
    index: int
    name: str
    outcome: Literal["PASS", "FAIL", "no-result"]
    seconds: DecimalString | None
    numbers_text: str | None


class GateReportStep(Frozen):
    name: str
    command: tuple[str, ...]
    exit_code: int
    elapsed_ms: int = Field(ge=0)
    passed: bool
    numbers: dict[str, int | str]
    detail: str


class GateReport(Frozen):
    schema_version: Literal["gate-report.v1"]
    gate: Literal["L00"]
    head: str
    result: Literal["PASS", "FAIL"]
    failed_step: str | None
    steps: tuple[GateReportStep, ...]


class LocalGateLog(Frozen):
    log_present: bool
    report_present: bool
    complete: bool = Field(description="True only if the log has a final verdict line.")
    steps: tuple[LogStep, ...]
    final_line: str | None
    tail: tuple[str, ...]
    report: GateReport | None
    status_disagreements: tuple[str, ...] = Field(
        description="Steps where this log and docs/STATUS.md disagree. STATUS.md is authoritative."
    )
    note: str


class LocalGateLogResponse(Frozen):
    meta: Meta
    data: LocalGateLog


class ConfigFile(Frozen):
    path: str
    config_id: str
    version: int
    sha256: Sha256Hex
    schema_path: str | None
    text: str


class Configs(Frozen):
    files: tuple[ConfigFile, ...]


class ConfigsResponse(Frozen):
    meta: Meta
    data: Configs
