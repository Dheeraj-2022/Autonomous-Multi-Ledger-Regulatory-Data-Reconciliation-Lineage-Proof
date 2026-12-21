"""L00 scale proof (docs/plans/L00-scale-plan.md): budgets, verdict, report, harness.

The real 1M and 10M runs happen on CI only (scale.yml). These tests check the harness's
logic in milliseconds and run it for real once on a tiny dataset.
"""

from __future__ import annotations

import ast
import dataclasses
import json
from fractions import Fraction
from pathlib import Path

import jsonschema
import pytest
from hypothesis import given
from hypothesis import strategies as st

from tools.scale import child, core, run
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


def test_verdict_baseline_without_generate_names_the_missing_generate() -> None:
    assert core.evaluate(10, 1, [step("baseline")], Budgets()) == ["generate_missing"]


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


# ---------------------------------------------------------------- the child runner (D5)

MIB = 1 << 20


def _measured(path: Path) -> dict[str, int]:
    loaded = json.loads(path.read_text("utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_child_reports_positive_peak_rss_for_this_platform(tmp_path: Path) -> None:
    """A 64 MiB allocation must show in the peak: a stub returning a constant would fail."""

    def allocate(_: list[str]) -> int:
        block = bytearray(64 * MIB)
        block[::4096] = b"x" * len(block[::4096])  # touch every page so it is resident
        return 0

    out = tmp_path / "rss.json"
    assert child.run_child(allocate, [], out) == 0
    measured = _measured(out)
    assert measured["exit_code"] == 0
    assert measured["peak_rss_bytes"] >= 64 * MIB


def test_child_propagates_cli_exit_code(tmp_path: Path) -> None:
    out = tmp_path / "rss.json"
    assert child.run_child(lambda _: 3, [], out) == 3
    assert _measured(out)["exit_code"] == 3

    def usage(_: list[str]) -> int:
        raise SystemExit(64)

    assert child.run_child(usage, [], out) == 64
    assert _measured(out)["exit_code"] == 64


@pytest.mark.parametrize(("code", "expected"), [(None, 0), ("bad usage", 1), (5, 5)])
def test_child_maps_system_exit_codes_like_the_interpreter(
    tmp_path: Path, code: int | str | None, expected: int
) -> None:
    def leave(_: list[str]) -> int:
        raise SystemExit(code)

    out = tmp_path / "rss.json"
    assert child.run_child(leave, [], out) == expected
    assert _measured(out)["exit_code"] == expected


def test_child_writes_report_even_when_cli_raises(tmp_path: Path) -> None:
    def broken(_: list[str]) -> int:
        msg = "boom"
        raise RuntimeError(msg)

    out = tmp_path / "rss.json"
    with pytest.raises(RuntimeError, match="boom"):
        child.run_child(broken, [], out)
    measured = _measured(out)
    assert measured["exit_code"] == 1
    assert measured["peak_rss_bytes"] > 0


def test_child_main_runs_a_real_entry_point(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "rss.json"
    assert child.main(["--rss-out", str(out), "--", "lp-verify", "--help"]) == 0
    assert "usage: lp-verify" in capsys.readouterr().out
    assert _measured(out)["exit_code"] == 0


def test_child_main_refuses_an_unknown_cli(tmp_path: Path) -> None:
    out = tmp_path / "rss.json"
    assert child.main(["--rss-out", str(out), "--", "rm", "-rf"]) == 64
    assert not out.exists()


# ---------------------------------------------------------------- the run (orchestration)

VERIFY_OK = "recall 100.0 %, missing 0, extra 0, mismatched 0\n"


class FakeOps:
    """Records what the run asks for; every command succeeds unless told otherwise."""

    def __init__(
        self,
        *,
        exit_codes: dict[str, int] | None = None,
        verify_output: str = VERIFY_OK,
        hashes: tuple[str, str] = ("a" * 64, "a" * 64),
        free: int = 100 * GIB,
    ) -> None:
        self.exit_codes = exit_codes or {}
        self.verify_output = verify_output
        self.hashes = list(hashes)
        self.free = free
        self.measured: list[tuple[str, list[str]]] = []
        self.removed: list[Path] = []

    def measure(self, name: core.StepName, argv: list[str]) -> run.Raw:
        self.measured.append((name, argv))
        output = self.verify_output if name == "verify" else "elapsed 1.000 s\n"
        return run.Raw(self.exit_codes.get(name, 0), output, 1_000, GIB)

    def tree_hash(self, _: Path) -> str:
        return self.hashes.pop(0)

    def remove(self, path: Path) -> None:
        self.removed.append(path)

    def runner(self, _: Path) -> RunnerInfo:
        return RunnerInfo("Linux", 4, 16 * GIB, self.free)

    def head(self) -> str:
        return "f" * 64


def _options(tmp_path: Path, **changes: object) -> run.Options:
    base = run.Options(
        rows=10_000_000,
        out=tmp_path / "out",
        report=tmp_path / "report.json",
        verify=True,
        determinism=True,
        baseline_rows=1_000_000,
        config=None,
        force=False,
        keep=False,
    )
    return dataclasses.replace(base, **changes)  # type: ignore[arg-type]


def _written(path: Path) -> dict[str, object]:
    loaded = json.loads(path.read_text("utf-8"))
    assert isinstance(loaded, dict)
    jsonschema.validate(loaded, core.load_schema())
    return loaded


def test_scale_run_order_arguments_and_cleanup(tmp_path: Path) -> None:
    ops = FakeOps()
    opts = _options(tmp_path)
    assert run.run_scale(opts, ops) == 0
    out = opts.out
    assert ops.measured == [
        ("baseline", [*run.generate_argv(1_000_000, out / "baseline", None)]),
        ("generate", [*run.generate_argv(10_000_000, out / "dataset", None)]),
        ("verify", ["lp-verify", "--dataset", str(out / "dataset")]),
        ("determinism", [*run.generate_argv(10_000_000, out / "again", None)]),
    ]
    assert run.generate_argv(5, out, None) == [
        "lp-chaos", "generate", "--seed", "42", "--rows", "5", "--evidence", "none",
        "--out", str(out),
    ]  # fmt: skip
    assert ops.removed == [out / "baseline", out / "again", out / "dataset"]
    report = _written(opts.report)
    assert report["result"] == "PASS"
    assert report["head"] == "f" * 64
    assert [s["name"] for s in report["steps"]] == [  # type: ignore[attr-defined]
        "baseline",
        "generate",
        "verify",
        "determinism",
    ]


def test_scale_run_passes_a_config_through(tmp_path: Path) -> None:
    ops = FakeOps()
    config = tmp_path / "small.v1.yaml"
    opts = _options(tmp_path, config=config, baseline_rows=None, determinism=False)
    assert run.run_scale(opts, ops) == 0
    assert ops.measured[0][1][-2:] == ["--config", str(config)]
    assert _written(opts.report)["config"] == str(config)


def test_scale_run_keep_leaves_datasets(tmp_path: Path) -> None:
    ops = FakeOps()
    assert run.run_scale(_options(tmp_path, keep=True), ops) == 0
    assert ops.removed == []


def test_scale_run_refuses_nonempty_out_without_force(tmp_path: Path) -> None:
    opts = _options(tmp_path)
    opts.out.mkdir()
    (opts.out / "left-over").write_text("x", "utf-8")
    ops = FakeOps()
    assert run.run_scale(opts, ops) == 2
    assert ops.measured == []
    assert not opts.report.exists()
    forced = FakeOps()
    assert run.run_scale(_options(tmp_path, force=True), forced) == 0
    assert forced.removed[0] == opts.out


def test_scale_run_refuses_short_disk_before_writing(tmp_path: Path) -> None:
    ops = FakeOps(free=1)
    assert run.run_scale(_options(tmp_path), ops) == 2
    assert ops.measured == []
    assert not (tmp_path / "out").exists()
    assert not (tmp_path / "report.json").exists()


def test_scale_run_reports_an_inexact_verify(tmp_path: Path) -> None:
    ops = FakeOps(verify_output="recall 99.8 %, missing 1, extra 0, mismatched 0\n")
    opts = _options(tmp_path, baseline_rows=None, determinism=False)
    assert run.run_scale(opts, ops) == 1
    report = _written(opts.report)
    assert report["failed_checks"] == ["verify_failed"]
    verify = report["steps"][1]  # type: ignore[index]
    assert verify["numbers"]["missing"] == 1
    assert verify["detail"] == "the oracle does not find exactly the manifest"


def test_scale_run_reports_differing_trees(tmp_path: Path) -> None:
    ops = FakeOps(hashes=("a" * 64, "b" * 64))
    opts = _options(tmp_path, baseline_rows=None, verify=False)
    assert run.run_scale(opts, ops) == 1
    assert _written(opts.report)["failed_checks"] == ["determinism_failed"]


def test_scale_run_stops_after_a_failed_generate(tmp_path: Path) -> None:
    ops = FakeOps(exit_codes={"generate": 137})
    opts = _options(tmp_path, baseline_rows=None)
    assert run.run_scale(opts, ops) == 1
    assert [name for name, _ in ops.measured] == ["generate"]
    report = _written(opts.report)
    assert report["failed_checks"] == ["generate_failed"]
    assert ops.removed == [opts.out / "dataset"]


def test_scale_cli_parses_options(tmp_path: Path) -> None:
    argv = [
        "run", "--rows", "1000000", "--verify", "--determinism", "--baseline-rows", "100000",
        "--out", str(tmp_path / "o"), "--report", str(tmp_path / "r.json"),
    ]  # fmt: skip
    opts = run.parse_options(argv)
    assert (opts.rows, opts.verify, opts.determinism, opts.baseline_rows) == (
        1_000_000,
        True,
        True,
        100_000,
    )
    assert (opts.config, opts.force, opts.keep) == (None, False, False)
    with pytest.raises(SystemExit):
        run.parse_options(["run", "--rows", "0", "--out", "o", "--report", "r"])


def test_scale_run_real_2500_rows_generate_verify_determinism(tmp_path: Path) -> None:
    """The real harness end to end on a tiny dataset: real child processes, real RSS."""
    import yaml  # noqa: PLC0415

    from ledgerproof.testing.chaos_generator.config import load_generator_config  # noqa: PLC0415

    root = Path(__file__).resolve().parents[2]
    data = load_generator_config(root / "config/generator/default.v1.yaml").model_dump(mode="json")
    data.update(
        min_per_subtype=2,
        batch_size_buckets=[[50, 90, 1]],
        currency_mix_bps={"INR": 2500, "USD": 2500, "EUR": 2500, "AED": 2500},
    )
    config = tmp_path / "small.v1.yaml"
    config.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    opts = run.Options(
        rows=2_500,
        out=tmp_path / "out",
        report=tmp_path / "L00-scale-2500.json",
        verify=True,
        determinism=True,
        baseline_rows=None,
        config=config,
        force=False,
        keep=False,
    )
    assert run.run_scale(opts, run.RealOps()) == 0
    report = _written(opts.report)
    assert report["result"] == "PASS"
    steps = report["steps"]
    assert isinstance(steps, list)
    assert [s["name"] for s in steps] == ["generate", "verify", "determinism"]
    for s in steps:
        assert s["exit_code"] == 0
        assert s["peak_rss_bytes"] > 32 * MIB
    assert steps[1]["numbers"]["recall"] == "100.0"
    assert steps[2]["numbers"]["tree_sha256"] == steps[2]["numbers"]["again_tree_sha256"]
    assert not (opts.out / "dataset").exists()
    assert not (opts.out / "again").exists()


def test_runner_info_describes_this_machine(tmp_path: Path) -> None:
    info = child.runner_info(tmp_path / "not" / "yet")
    assert info.cpu_count > 0
    assert info.disk_free_bytes > 0
    assert info.mem_total_bytes is not None
    assert info.mem_total_bytes > 64 * MIB
