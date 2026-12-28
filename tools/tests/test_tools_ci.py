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
    "gate-L01",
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


def test_ci_l01_gate_runs_phase_1_on_the_l01_images_and_uploads_the_report(
    workflow: dict[str, Any],
) -> None:
    gate = jobs(workflow)["gate-L01"]
    assert gate["needs"] == ["static", "test"]
    runs = [s.get("run") for s in steps(gate)]
    assert runs.index("make bootstrap") < runs.index("make pull-L01")
    assert runs.index("make pull-L01") < runs.index("make gate-L01 PHASE=1")
    [upload] = [s for s in steps(gate) if s.get("uses", "").startswith("actions/upload-artifact@")]
    assert upload["if"] == "always()"
    assert upload["with"]["path"] == "out/gates/L01-report.json"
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
            used.update(word for word in words[1:] if "=" not in word)  # VAR=value is no target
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


# ---------------------------------------------------------------- scale.yml (L00 scale plan D3)

SCALE_WORKFLOW = ROOT / ".github" / "workflows" / "scale.yml"
SCALE_JOBS = {"scale-1m", "scale-10m"}


@pytest.fixture(scope="module")
def scale() -> dict[str, Any]:
    loaded = yaml.safe_load(SCALE_WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return {("on" if key is True else str(key)): value for key, value in loaded.items()}


def scale_lines(job: dict[str, Any]) -> list[str]:
    return [step["run"] for step in steps(job) if "run" in step]


def scale_runs(job: dict[str, Any]) -> list[str]:
    return [line for line in scale_lines(job) if line.startswith("make scale-L00 ")]


def test_scale_actions_pinned_by_sha() -> None:
    lines = SCALE_WORKFLOW.read_text(encoding="utf-8").splitlines()
    uses = [m for m in (_USES.match(line) for line in lines) if m]
    assert uses, "scale.yml uses no actions: the pin check would pass vacuously"
    for match in uses:
        assert _PINNED.match(match["ref"]), f"{match['ref']} is not pinned to a commit SHA"
        assert _VERSION_COMMENT.match(match["comment"]), match["ref"]


def test_scale_token_is_read_only(scale: dict[str, Any]) -> None:
    assert scale["permissions"] == {"contents": "read"}
    for name, job in jobs(scale).items():
        assert "permissions" not in job, f"job {name} must not widen the token"


def test_scale_triggers(scale: dict[str, Any]) -> None:
    triggers = scale["on"]
    assert set(triggers) == {"pull_request", "workflow_dispatch", "schedule"}
    [cron] = triggers["schedule"]
    assert len(cron["cron"].split()) == 5


def test_scale_1m_runs_on_prs_and_10m_never_does(scale: dict[str, Any]) -> None:
    assert set(jobs(scale)) == SCALE_JOBS
    assert jobs(scale)["scale-1m"]["if"] == "github.event_name != 'schedule'"
    assert jobs(scale)["scale-10m"]["if"] == "github.event_name != 'pull_request'"


def test_scale_jobs_have_timeouts_and_pinned_runners(scale: dict[str, Any]) -> None:
    limits = {"scale-1m": 90, "scale-10m": 300}
    for name, job in jobs(scale).items():
        assert 0 < job["timeout-minutes"] <= limits[name], name
        assert job["runs-on"] == "ubuntu-24.04", name


def test_scale_checkouts_never_persist_credentials(scale: dict[str, Any]) -> None:
    for name, job in jobs(scale).items():
        [checkout] = [s for s in steps(job) if s.get("uses", "").startswith("actions/checkout@")]
        assert checkout["with"]["persist-credentials"] is False, name


def test_scale_uploads_every_report_always(scale: dict[str, Any]) -> None:
    for name, job in jobs(scale).items():
        [upload] = [
            s for s in steps(job) if s.get("uses", "").startswith("actions/upload-artifact@")
        ]
        assert upload["if"] == "always()", name
        assert upload["with"]["path"] == "out/scale/*.json", name
        assert upload["with"]["if-no-files-found"] == "error", name
        for line in scale_runs(job):
            assert "--report out/scale/" in line, line


def test_scale_1m_job_proves_generate_verify_determinism_and_slow_tests(
    scale: dict[str, Any],
) -> None:
    job = jobs(scale)["scale-1m"]
    assert "make test-slow" in scale_lines(job)
    [one_million] = [line for line in scale_runs(job) if "--rows 1000000 " in line]
    assert "--verify" in one_million
    assert "--determinism" in one_million


def test_scale_10m_job_generates_against_a_1m_baseline_without_verify(
    scale: dict[str, Any],
) -> None:
    """Plan D2: lp-verify at 10M waits for the owner's decision, so it is not run."""
    job = jobs(scale)["scale-10m"]
    [ten_million] = [line for line in scale_runs(job) if "--rows 10000000 " in line]
    assert "--baseline-rows 1000000" in ten_million
    assert "--verify" not in ten_million
    for run in [s for s in steps(job) if s.get("run", "").startswith("make scale-L00 ")]:
        assert run["if"] == "${{ !cancelled() }}", run["run"]


def test_scale_make_targets_exist(scale: dict[str, Any]) -> None:
    documented = {name for name, _ in make_help.targets(ROOT / "Makefile")}
    used = {
        line.split()[1]
        for job in jobs(scale).values()
        for line in scale_lines(job)
        if line.startswith("make ")
    }
    assert used == {"test-slow", "scale-L00"}
    assert used <= documented


def test_scale_runs_no_inline_secrets_or_curl_pipes(scale: dict[str, Any]) -> None:
    text = SCALE_WORKFLOW.read_text(encoding="utf-8")
    assert not [e for e in _EXPRESSION.findall(text) if "secrets." in e]
    assert "pull_request_target" not in text
    for job in jobs(scale).values():
        for line in scale_lines(job):
            assert not re.search(r"curl[^|]*\|\s*(ba)?sh", line), line


def test_ci_test_job_uses_the_ci_hypothesis_profile(workflow: dict[str, Any]) -> None:
    """A11 review: conftest's 1,000-example `ci` profile was never selected on CI."""
    job = workflow["jobs"]["test"]
    assert job["env"]["HYPOTHESIS_PROFILE"] == "ci"
    conftest = (ROOT / "conftest.py").read_text(encoding="utf-8")
    assert 'register_profile(\n    "ci",' in conftest


def test_l01_stack_tests_are_selected_only_by_their_own_target() -> None:
    """`make check` and `gate-L00` must never need the L01 stack."""
    recipes = (ROOT / "Makefile").read_text(encoding="utf-8")
    selections = re.findall(r'pytest -m (?:"([^"]+)"|(\S+))', recipes)
    markers = [quoted or bare for quoted, bare in selections]
    assert markers == [
        "not integration and not slow and not integration_l01",
        "integration",
        "integration_l01",
        "slow and not integration_l01",
    ]


def test_l01_targets_use_both_compose_files_and_lint_covers_the_second() -> None:
    recipes = (ROOT / "Makefile").read_text(encoding="utf-8")
    extra = "infra/compose/docker-compose.l01.yml"
    assert f"python -m tools.check_compose --file {extra}" in recipes
    assert f"python -m tools.stack --file {extra} pull" in recipes
    assert f"python -m tools.stack --file {extra} up" in recipes
    assert "python -m ledgerproof.ingestion.store.migrate" in recipes
