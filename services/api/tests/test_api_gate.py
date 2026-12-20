"""The local gate log is reported as-is, separately from STATUS.md, and never completed."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from fastapi.testclient import TestClient


def _write_log(root: Path, text: str) -> None:
    gates = root / "out" / "gates"
    gates.mkdir(parents=True, exist_ok=True)
    (gates / "L00-gate.log").write_text(text, "utf-8")


def test_api_gate_absent_log_is_reported_absent(
    sandbox_repo: Path, client_for: Callable[[Path], TestClient]
) -> None:
    res = client_for(sandbox_repo).get("/api/v1/gate/local-log")
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["log_present"] is False
    assert data["report_present"] is False
    assert data["complete"] is False
    assert data["steps"] == []


def test_api_gate_interrupted_log(
    sandbox_repo: Path, interrupted_log: str, client_for: Callable[[Path], TestClient]
) -> None:
    _write_log(sandbox_repo, interrupted_log)
    body = client_for(sandbox_repo).get("/api/v1/gate/local-log").json()
    data = body["data"]
    assert data["log_present"] is True
    assert data["complete"] is False
    assert data["final_line"] is None
    assert [(s["index"], s["name"], s["outcome"]) for s in data["steps"]] == [
        (0, "images", "PASS"),
        (1, "stack", "PASS"),
        (2, "check", "PASS"),
        (3, "generate", "PASS"),
        (4, "verify", "no-result"),
    ]
    assert data["steps"][2]["seconds"] == "1004.250"
    assert data["steps"][4]["seconds"] is None
    # STATUS.md says step 2 is partial: the disagreement is named, not resolved.
    [disagreement] = data["status_disagreements"]
    assert "check" in disagreement
    assert "partial" in disagreement
    assert body["meta"]["sources"][0]["kind"] == "local-artifact"


def test_api_gate_completed_log_with_valid_report(
    sandbox_repo: Path, client_for: Callable[[Path], TestClient]
) -> None:
    _write_log(sandbox_repo, "=== gate-L00 [0/7] images\ngate-L00: FAIL (report: x)\n")
    report = {
        "schema_version": "gate-report.v1",
        "gate": "L00",
        "head": "abc",
        "result": "FAIL",
        "failed_step": "images",
        "steps": [
            {
                "name": "images",
                "command": ["docker", "image", "inspect"],
                "exit_code": 1,
                "elapsed_ms": 10,
                "passed": False,
                "numbers": {"images": 3, "note": "x"},
                "detail": "run `make pull`",
            }
        ],
    }
    (sandbox_repo / "out" / "gates" / "L00-report.json").write_text(json.dumps(report), "utf-8")
    data = client_for(sandbox_repo).get("/api/v1/gate/local-log").json()["data"]
    assert data["complete"] is True
    assert data["final_line"] == "gate-L00: FAIL (report: x)"
    assert data["report"]["result"] == "FAIL"
    assert data["steps"][0]["outcome"] == "no-result"


def test_api_gate_rejects_report_breaking_its_schema(
    sandbox_repo: Path, interrupted_log: str, client_for: Callable[[Path], TestClient]
) -> None:
    _write_log(sandbox_repo, interrupted_log)
    bad = {"schema_version": "gate-report.v1", "gate": "L00", "surprise": 1}
    (sandbox_repo / "out" / "gates" / "L00-report.json").write_text(json.dumps(bad), "utf-8")
    res = client_for(sandbox_repo).get("/api/v1/gate/local-log")
    assert res.status_code == 500
    assert res.json()["error"]["code"] == "artifact_malformed"
