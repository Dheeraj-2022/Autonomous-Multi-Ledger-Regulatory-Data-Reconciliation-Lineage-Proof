"""The CI workflow's security and coverage properties, checked statically (plan Task 7)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from tools import make_help

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
REQUIRED_JOBS = {
    "static",
    "test",
    "float-ban",
    "import-contracts",
    "secret-scan",
    "dependency-audit",
    "terraform",
    "gate-L00",
}
_USES = re.compile(r"^\s*(?:-\s+)?uses:\s*(?P<ref>\S+)(?P<comment>.*)$")
_PINNED = re.compile(r"^[\w.-]+/[\w.-]+(?:/[\w./-]+)?@[0-9a-f]{40}$")
_VERSION_COMMENT = re.compile(r"^\s+#\s+v\d+\.\d+\.\d+$")
_EXPRESSION = re.compile(r"\$\{\{.*?\}\}")


@pytest.fixture(scope="module")
def workflow() -> dict[str, Any]:
    loaded = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    # PyYAML (YAML 1.1) reads the bare key `on` as boolean True; GitHub reads "on".
    return {("on" if key is True else str(key)): value for key, value in loaded.items()}


def jobs(workflow: dict[str, Any]) -> dict[str, dict[str, Any]]:
    found = workflow["jobs"]
    assert isinstance(found, dict)
    return found


def steps(job: dict[str, Any]) -> list[dict[str, Any]]:
    found = job["steps"]
    assert isinstance(found, list)
    return found


def run_lines(workflow: dict[str, Any]) -> list[str]:
    return [step["run"] for job in jobs(workflow).values() for step in steps(job) if "run" in step]


def test_ci_actions_pinned_by_sha() -> None:
    refs = [_USES.match(line) for line in WORKFLOW.read_text(encoding="utf-8").splitlines()]
    uses = [m for m in refs if m]
    assert uses, "the workflow uses no actions: the pin check would pass vacuously"
    for match in uses:
        assert _PINNED.match(match["ref"]), f"{match['ref']} is not pinned to a commit SHA"
        assert _VERSION_COMMENT.match(match["comment"]), (
            f"{match['ref']} needs a '# vX.Y.Z' comment naming the pinned release"
        )


def test_ci_has_required_jobs(workflow: dict[str, Any]) -> None:
    assert set(jobs(workflow)) == REQUIRED_JOBS


def test_ci_token_is_read_only(workflow: dict[str, Any]) -> None:
    assert workflow["permissions"] == {"contents": "read"}
    for name, job in jobs(workflow).items():
        assert "permissions" not in job, f"job {name} must not widen the token"


def test_ci_concurrency_cancels_superseded_runs_except_on_main(
    workflow: dict[str, Any],
) -> None:
    concurrency = workflow["concurrency"]
    assert "github.ref" in concurrency["group"]
    assert concurrency["cancel-in-progress"] == "${{ github.ref != 'refs/heads/main' }}"


def test_ci_triggers(workflow: dict[str, Any]) -> None:
    triggers = workflow["on"]
    assert isinstance(triggers, dict)
    assert set(triggers) == {"push", "pull_request", "workflow_dispatch"}
    assert triggers["push"]["branches"] == ["main", "layer/**"]


def test_ci_every_job_has_a_timeout_and_a_pinned_runner(workflow: dict[str, Any]) -> None:
    for name, job in jobs(workflow).items():
        assert 0 < job["timeout-minutes"] <= 45, name
        runner = job["runs-on"]
        if runner == "${{ matrix.os }}":
            runners = [leg["os"] for leg in job["strategy"]["matrix"]["include"]]
        else:
            runners = [runner]
        for label in runners:
            assert not label.endswith("-latest"), f"job {name}: pin the runner image, not {label}"


def test_ci_checkouts_never_persist_credentials(workflow: dict[str, Any]) -> None:
    checkouts = [
        (name, step)
        for name, job in jobs(workflow).items()
        for step in steps(job)
        if step.get("uses", "").startswith("actions/checkout@")
    ]
    assert {name for name, _ in checkouts} == REQUIRED_JOBS  # every job checks out once
    for name, step in checkouts:
        assert step["with"]["persist-credentials"] is False, name


def test_ci_secret_scan_reads_full_history(workflow: dict[str, Any]) -> None:
    [checkout] = [
        s
        for s in steps(jobs(workflow)["secret-scan"])
        if s.get("uses", "").startswith("actions/checkout@")
    ]
    assert checkout["with"]["fetch-depth"] == 0
    assert "make secrets-scan" in [s.get("run") for s in steps(jobs(workflow)["secret-scan"])]


def test_ci_static_covers_both_os_from_a_space_and_ampersand_path(
    workflow: dict[str, Any],
) -> None:
    static = jobs(workflow)["static"]
    legs = {leg["os"]: leg["lint"] for leg in static["strategy"]["matrix"]["include"]}
    # Linux runs every lint, containers included; Windows runners cannot run Linux
    # containers, so they run the container-free half (ADR-0001 addendum 3).
    assert legs == {"ubuntu-24.04": "lint", "windows-2025": "lint-host"}
    assert static["strategy"]["fail-fast"] is False
    assert static["defaults"]["run"]["working-directory"] == "a b&c"
    [checkout] = [s for s in steps(static) if s.get("uses", "").startswith("actions/checkout@")]
    assert checkout["with"]["path"] == "a b&c"
    assert "make ${{ matrix.lint }} typecheck" in [s.get("run") for s in steps(static)]


def test_ci_gate_needs_static_and_test_and_uploads_the_report(
    workflow: dict[str, Any],
) -> None:
    gate = jobs(workflow)["gate-L00"]
    assert gate["needs"] == ["static", "test"]
    runs = [s.get("run") for s in steps(gate)]
    assert runs.index("make pull") < runs.index("make gate-L00")
    [upload] = [s for s in steps(gate) if s.get("uses", "").startswith("actions/upload-artifact@")]
    assert upload["if"] == "always()"
    assert upload["with"]["path"] == "out/gates/L00-report.json"
    assert upload["with"]["if-no-files-found"] == "error"


def test_ci_make_targets_exist(workflow: dict[str, Any]) -> None:
    documented = {name for name, _ in make_help.targets(ROOT / "Makefile")}
    matrix_targets = {
        leg["lint"] for leg in jobs(workflow)["static"]["strategy"]["matrix"]["include"]
    }
    used: set[str] = set(matrix_targets)
    for line in run_lines(workflow):
        words = _EXPRESSION.sub("", line).split()
        if words[:1] == ["make"]:
            used.update(words[1:])
    assert len(used) > len(matrix_targets), "no make targets found: vacuous check"
    assert used <= documented, f"unknown make targets: {sorted(used - documented)}"


def test_ci_runs_no_inline_secrets_or_curl_pipes(workflow: dict[str, Any]) -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    expressions = _EXPRESSION.findall(text)
    assert expressions, "no expressions found: vacuous check"
    assert not [e for e in expressions if "secrets." in e]  # L00 CI needs no secrets
    assert "pull_request_target" not in text
    for line in run_lines(workflow):
        assert not re.search(r"curl[^|]*\|\s*(ba)?sh", line), line


def test_ci_test_job_uses_the_ci_hypothesis_profile(workflow: dict[str, Any]) -> None:
    """A11 review: conftest's 1,000-example `ci` profile was never selected on CI."""
    job = workflow["jobs"]["test"]
    assert job["env"]["HYPOTHESIS_PROFILE"] == "ci"
    conftest = (ROOT / "conftest.py").read_text(encoding="utf-8")
    assert 'register_profile(\n    "ci",' in conftest
