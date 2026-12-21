"""STATUS.md is the authority on L00 gate state; the parser never upgrades a step."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ledgerproof.api.errors import ArtifactMalformedError
from ledgerproof.api.readers.status_md import parse_status


def test_api_status_parses_the_real_status_md(repo_root: Path) -> None:
    report = parse_status((repo_root / "docs" / "STATUS.md").read_text("utf-8"))
    assert [s.index for s in report.steps] == list(range(8))
    assert [s.name for s in report.steps] == [
        "images",
        "stack",
        "check",
        "generate",
        "verify",
        "determinism",
        "golden validate",
        "golden rebuild",
    ]
    # The 2026-12-21 clean-clone run passed all 8 steps and closed the exit gate. The parser
    # still never reports "passed" (ADR-0006): without "pending" the state is "unrecognized".
    assert [s.state for s in report.steps] == ["passed"] * 8
    assert report.exit_gate == "unrecognized"
    assert "from a clean clone" in report.layer_state
    assert "pending" not in report.layer_state.lower()
    assert report.evidence_heading.startswith("L00 exit gate: clean-clone run")
    assert report.evidence_context == "fresh GitHub clone, Windows 11, 2026-12-21"
    assert report.to_close is None
    assert len(report.known_gaps) == 8
    assert report.known_gaps[0].title.startswith("Golden v1 has no DENY verdict")
    assert report.counts == {"passed": 8, "partial": 0, "not-run": 0, "unrecognized": 0}


def _status_with(row: str) -> str:
    return (
        "| L00 | Foundation | **Built; full run pending** | x | y |\n\n"
        "## L00 exit gate: evidence (local, 2026-12-20)\n\n"
        "| Gate step | Criterion | Result | How it was proven |\n"
        "|---|---|---|---|\n"
        f"{row}\n\n"
        "## Known gaps\n\n1. **One.** text\n"
    )


@pytest.mark.parametrize(
    ("result", "state"),
    [
        ("**PASS**: ok", "passed"),
        ("**partial**", "partial"),
        ("**not run at 100K**. x", "not-run"),
        ("PASS (unbolded)", "unrecognized"),
        ("**FAIL**", "unrecognized"),
        ("looks fine", "unrecognized"),
    ],
)
def test_api_status_states_are_never_guessed(result: str, state: str) -> None:
    report = parse_status(_status_with(f"| 0 images | c | {result} | p |"))
    assert report.steps[0].state == state


@pytest.mark.parametrize(
    "text",
    [
        "",
        "# Status\n\nno tables here\n",
        _status_with("| 0 images | c | **PASS** | p |").replace("| Result |", "| Outcome |"),
        _status_with("| 0 images | c | **PASS** |"),
        _status_with("| x images | c | **PASS** | p |"),
        _status_with("| 0 images | c | **PASS** | p |").replace("| L00 |", "| L0 |"),
    ],
)
def test_api_status_malformed_is_an_error_not_a_default(text: str) -> None:
    with pytest.raises(ArtifactMalformedError):
        parse_status(text)


def test_api_status_exit_never_claims_passed() -> None:
    text = _status_with("| 0 images | c | **PASS** | p |").replace(
        "Built; full run pending", "Done"
    )
    assert parse_status(text).exit_gate == "unrecognized"


def test_api_status_endpoint(client: TestClient, repo_root: Path) -> None:
    res = client.get("/api/v1/status")
    assert res.status_code == 200
    body = res.json()
    assert body["meta"]["data_class"] == "repository-document"
    [source] = body["meta"]["sources"]
    assert source["path"] == "docs/STATUS.md"
    assert source["kind"] == "repository"
    assert body["data"]["exit_gate"] == "unrecognized"  # never "passed" (ADR-0006)


def test_api_status_endpoint_reports_malformed_file(
    sandbox_repo: Path, client_for: Callable[[Path], TestClient]
) -> None:
    (sandbox_repo / "docs" / "STATUS.md").write_text("# Status\n", "utf-8")
    res = client_for(sandbox_repo).get("/api/v1/status")
    assert res.status_code == 500
    assert res.json()["error"]["code"] == "artifact_malformed"
