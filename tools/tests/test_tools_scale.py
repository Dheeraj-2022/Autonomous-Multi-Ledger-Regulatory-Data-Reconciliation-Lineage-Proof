"""L00 scale proof (docs/plans/L00-scale-plan.md): budgets, verdict, report, harness.

The real 1M and 10M runs happen on CI only (scale.yml). These tests check the harness's
logic in milliseconds and run it for real once on a tiny dataset.
"""

from __future__ import annotations

import ast
import json
from fractions import Fraction
from pathlib import Path

import jsonschema
import pytest
from hypothesis import given
from hypothesis import strategies as st

from tools.scale import core
from tools.scale.core import Budgets, RunnerInfo, Step

GIB = 1 << 30
RUNNER = RunnerInfo(os="Linux", cpu_count=4, mem_total_bytes=16 * GIB, disk_free_bytes=14 * GIB)
SCALE_DIR = Path(__file__).resolve().parents[1] / "scale"


def step(
    name: core.StepName,
    *,
    elapsed_ms: int = 1_000,
    rss: int | None = GIB,
    passed: bool = True,
    exit_code: int = 0,
) -> Step:
    return Step(
        name=name,
        argv=("lp-chaos", "generate"),
        exit_code=exit_code,
        elapsed_ms=elapsed_ms,
        peak_rss_bytes=rss,
        passed=passed,
        detail="" if passed else "why",
        numbers={},
    )


# ---------------------------------------------------------------- the verdict


def test_verdict_pass_within_budgets() -> None:
    steps = [step("generate"), step("verify"), step("determinism")]
    assert core.evaluate(1_000_000, None, steps, Budgets()) == []


def test_verdict_fails_generate_rss_over_budget() -> None:
    budget = Budgets().generate_peak_rss_bytes
    assert budget == 3 * GIB // 2
    assert core.evaluate(10, None, [step("generate", rss=budget)], Budgets()) == []
    over = [step("generate", rss=budget + 1)]
    assert core.evaluate(10, None, over, Budgets()) == ["generate_peak_rss_over_budget"]


def test_verdict_rss_budget_applies_to_every_generate_but_not_verify() -> None:
    big = 2 * GIB
    steps = [
        step("baseline", rss=big),
        step("generate"),
        step("determinism", rss=big),
        step("verify", rss=big),
    ]
    assert core.evaluate(10, 1, steps, Budgets()) == [
        "baseline_peak_rss_over_budget",
        "determinism_peak_rss_over_budget",
    ]


def test_verdict_fails_superlinear_time() -> None:
    """10M against a 1M baseline: exactly 12x (10 x 6/5) passes, one ms more fails."""
    base = step("baseline", elapsed_ms=1_000)
    on_limit = [base, step("generate", elapsed_ms=12_000)]
    assert core.evaluate(10_000_000, 1_000_000, on_limit, Budgets()) == []
    over = [base, step("generate", elapsed_ms=12_001)]
    assert core.evaluate(10_000_000, 1_000_000, over, Budgets()) == ["generate_superlinear_time"]


def test_verdict_needs_the_baseline_it_was_promised() -> None:
    assert core.evaluate(10, 1, [step("generate")], Budgets()) == ["baseline_missing"]


def test_verdict_needs_a_generate_step() -> None:
    assert core.evaluate(10, None, [step("verify")], Budgets()) == ["generate_missing"]


def test_verdict_fails_verify_not_exact() -> None:
    steps = [step("generate"), step("verify", passed=False)]
    assert core.evaluate(10, None, steps, Budgets()) == ["verify_failed"]


def test_verdict_fails_determinism_tree_hash_differs() -> None:
    steps = [step("generate"), step("determinism", passed=False)]
    assert core.evaluate(10, None, steps, Budgets()) == ["determinism_failed"]


def test_verdict_fails_nonzero_exit_or_missing_rss() -> None:
    assert core.evaluate(10, None, [step("generate", exit_code=137)], Budgets()) == [
        "generate_failed"
    ]
    assert core.evaluate(10, None, [step("generate", rss=None)], Budgets()) == [
        "generate_peak_rss_missing"
    ]


@given(
    rows=st.integers(1, 10**8),
    baseline_rows=st.integers(1, 10**8),
    base_ms=st.integers(1, 10**7),
    gen_ms=st.integers(0, 10**9),
)
def test_ratio_math_is_exact_integer_math(
    rows: int, baseline_rows: int, base_ms: int, gen_ms: int
) -> None:
    steps = [step("baseline", elapsed_ms=base_ms), step("generate", elapsed_ms=gen_ms)]
    superlinear = "generate_superlinear_time" in core.evaluate(
        rows, baseline_rows, steps, Budgets()
    )
    assert superlinear == (gen_ms * baseline_rows * 5 > 6 * rows * base_ms)


def test_scale_package_has_no_float() -> None:
    """The float-ban (semgrep) scans **/src/** only, so tools/scale guards itself."""
    files = sorted(SCALE_DIR.glob("*.py"))
    assert files, "no tools/scale sources: vacuous check"
    for path in files:
        tree = ast.parse(path.read_text("utf-8"))
        for node in ast.walk(tree):
            assert not (isinstance(node, ast.Constant) and isinstance(node.value, float)), path
            assert not (isinstance(node, ast.Name) and node.id == "float"), path
            if path.name == "core.py":
                assert not isinstance(node, ast.Div), f"{path}: use // or Fraction"


# ---------------------------------------------------------------- disk pre-flight


def test_disk_need_scales_with_rows_and_doubles_for_determinism() -> None:
    assert core.need_bytes(1_000_000, determinism=False) == 1_000_000 * 492 * 5 // 4
    assert core.need_bytes(1_000_000, determinism=True) == 2 * 1_000_000 * 492 * 5 // 4


def test_disk_preflight_refuses_when_free_space_short() -> None:
    need = core.need_bytes(10_000_000, determinism=False)
    assert core.preflight(10_000_000, determinism=False, free_bytes=need) is None
    refused = core.preflight(10_000_000, determinism=False, free_bytes=need - 1)
    assert refused is not None
    assert "10000000 rows need" in refused
    assert str(need) in refused


# ---------------------------------------------------------------- the report


def _report(failed: list[str] | None = None) -> dict[str, object]:
    steps = [step("baseline"), step("generate"), step("verify")]
    return core.build_report(
        head="a" * 64,
        runner=RUNNER,
        rows=10_000_000,
        baseline_rows=1_000_000,
        config="config/generator/default.v1.yaml",
        budgets=Budgets(),
        steps=steps,
        failed=failed or [],
    )


def test_report_validates_against_schema() -> None:
    report = _report()
    jsonschema.validate(report, core.load_schema())
    assert report["result"] == "PASS"
    assert report["budgets"] == {
        "generate_peak_rss_bytes": 3 * GIB // 2,
        "time_slack": "6/5",
    }
    failed = _report(["generate_superlinear_time"])
    jsonschema.validate(failed, core.load_schema())
    assert failed["result"] == "FAIL"
    assert failed["failed_checks"] == ["generate_superlinear_time"]


def test_report_rejects_float_bytes() -> None:
    report = _report()
    steps = report["steps"]
    assert isinstance(steps, list)
    steps[0]["peak_rss_bytes"] = 1.5
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(report, core.load_schema())


def test_report_round_trips_through_json_unchanged() -> None:
    report = _report()
    assert json.loads(json.dumps(report)) == report


def test_time_slack_is_a_fraction_not_a_float() -> None:
    assert Budgets().time_slack == Fraction(6, 5)
