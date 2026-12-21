"""gate-L00 (plan Task 16): thresholds, stop-at-first-failure and the report.

The gate's steps run real tools for minutes; these tests drive it with a fake runner, so
they check its logic in milliseconds. The real run is `make gate-L00`.
"""

from __future__ import annotations

import io
import json
from collections.abc import Sequence
from pathlib import Path

import jsonschema
import pytest

from tools.gates import l00
from tools.gates.l00 import Outcome, StepResult

VERIFY_OK = "recall 100.0 %, missing 0, extra 0, mismatched 0\n"
GOLDEN_OK = "100 records, 12/12 sub-types\nOK\n"


# ---------------------------------------------------------------- pure step checks


def test_gate_fails_on_slow_generate() -> None:
    assert l00.check_generate(Outcome(0, "", 60_000)).passed
    slow = l00.check_generate(Outcome(0, "", 61_000))
    assert not slow.passed
    assert "61.000 s > 60 s" in slow.detail
    assert slow.numbers["elapsed_ms"] == 61_000


def test_gate_generate_needs_exit_0() -> None:
    assert not l00.check_generate(Outcome(2, "lp-chaos: bad", 1_000)).passed


def test_gate_fails_on_extra_break() -> None:
    assert l00.check_verify(Outcome(0, VERIFY_OK, 9_000)).passed
    extra = l00.check_verify(
        Outcome(1, "recall 100.0 %, missing 0, extra 1, mismatched 0\n", 9_000)
    )
    assert not extra.passed
    assert extra.numbers == {"recall": "100.0", "missing": 0, "extra": 1, "mismatched": 0}


@pytest.mark.parametrize(
    "output",
    [
        "recall 99.8 %, missing 1, extra 0, mismatched 0\n",
        "recall 100.0 %, missing 0, extra 0, mismatched 2\n",
        "nothing parseable\n",
    ],
)
def test_gate_verify_needs_full_recall_and_no_difference(output: str) -> None:
    assert not l00.check_verify(Outcome(0, output, 1)).passed


def test_gate_verify_trusts_the_numbers_not_only_the_exit_code() -> None:
    assert not l00.check_verify(Outcome(1, VERIFY_OK, 1)).passed


def test_gate_stack_reads_the_healthy_time() -> None:
    ok = l00.check_stack(Outcome(0, "stack healthy in 42.5s\n", 43_000))
    assert ok.passed
    assert ok.numbers == {"healthy_s": "42.5"}
    assert not l00.check_stack(Outcome(1, "stack: not healthy after 180.0s\n", 1)).passed


@pytest.mark.parametrize(
    ("output", "code", "passed"),
    [
        (GOLDEN_OK, 0, True),
        ("99 records, 12/12 sub-types\nFAILED: 1 problem(s)\n", 1, False),
        ("100 records, 11/12 sub-types\nOK\n", 0, False),
        (GOLDEN_OK, 1, False),
    ],
)
def test_gate_golden_validate(output: str, code: int, passed: bool) -> None:
    assert l00.check_golden_validate(Outcome(code, output, 1)).passed is passed


def test_gate_images_names_make_pull(monkeypatch: pytest.MonkeyPatch) -> None:
    present = {"a@sha256:1"}

    def inspect(argv: Sequence[str]) -> Outcome:
        return Outcome(0 if argv[-1] in present else 1, "", 1)

    result = l00.check_images(["a@sha256:1", "b@sha256:2"], inspect)
    assert not result.passed
    assert "run `make pull`" in result.detail
    assert "b@sha256:2" in result.detail
    assert l00.check_images(["a@sha256:1"], inspect).passed


def test_gate_make_check_pass_has_no_detail() -> None:
    assert l00.check_make(Outcome(0, "", 1_000)) == l00.Check(True)
    failed = l00.check_make(Outcome(2, "", 1_000))
    assert not failed.passed
    assert failed.detail == "make check exited 2"


def test_gate_determinism_equal_hashes_pass_without_detail() -> None:
    found = l00.check_determinism(Outcome(0, "", 1_000), "a" * 64, "a" * 64)
    assert found.passed
    assert found.detail == ""
    assert found.numbers == {"tree_sha256": "a" * 64, "again_tree_sha256": "a" * 64}


def test_gate_determinism_differing_hashes_fail_with_detail() -> None:
    found = l00.check_determinism(Outcome(0, "", 1_000), "a" * 64, "b" * 64)
    assert not found.passed
    assert found.detail == "the two runs differ"
    assert found.numbers["again_tree_sha256"] == "b" * 64


def test_gate_determinism_needs_exit_0() -> None:
    found = l00.check_determinism(Outcome(3, "", 1_000), "a" * 64, "a" * 64)
    assert not found.passed
    assert found.detail == "lp-chaos exited 3"


def test_gate_step_result_never_carries_failure_text_on_a_pass() -> None:
    outcome = Outcome(0, "", 7)
    passed = l00.step_result("check", ["make", "check"], outcome, l00.Check(True, "stale text"))
    assert passed.passed
    assert passed.detail == ""
    failed = l00.step_result("check", ["make", "check"], outcome, l00.Check(False, "why"))
    assert failed.detail == "why"
    assert (failed.name, failed.command, failed.elapsed_ms) == ("check", ["make", "check"], 7)


def test_gate_same_files_compares_bytes(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    for side in ("a", "b"):
        (tmp_path / side / "x.json").write_bytes(b"{}\n")
    assert l00.same_files(tmp_path / "a", tmp_path / "b", ["x.json"]) == []
    (tmp_path / "b" / "x.json").write_bytes(b"{} \n")
    assert l00.same_files(tmp_path / "a", tmp_path / "b", ["x.json"]) == ["x.json"]
    assert l00.same_files(tmp_path / "a", tmp_path / "b", ["absent.json"]) == ["absent.json"]


# ---------------------------------------------------------------- the whole gate


class FakeSteps:
    """Every step passes unless named in ``fail``; records which steps ran."""

    def __init__(self, fail: str = "") -> None:
        self.fail = fail
        self.ran: list[str] = []

    def __call__(self, name: str) -> StepResult:
        self.ran.append(name)
        return StepResult(
            name=name,
            command=["fake", name],
            exit_code=1 if name == self.fail else 0,
            elapsed_ms=5,
            passed=name != self.fail,
            numbers={"n": 1},
            detail="broken" if name == self.fail else "",
        )


def test_gate_runs_every_step_in_order_and_writes_the_report(tmp_path: Path) -> None:
    steps = FakeSteps()
    report_path = tmp_path / "L00-report.json"
    assert l00.run_gate(steps, report_path, head="abc") == 0
    assert steps.ran == list(l00.STEP_NAMES)
    report = json.loads(report_path.read_text("utf-8"))
    assert report["result"] == "PASS"
    assert [s["name"] for s in report["steps"]] == list(l00.STEP_NAMES)


def test_gate_stops_at_the_first_failure(tmp_path: Path) -> None:
    steps = FakeSteps(fail="verify")
    report_path = tmp_path / "L00-report.json"
    assert l00.run_gate(steps, report_path, head="abc") == 1
    assert steps.ran[-1] == "verify"
    assert "determinism" not in steps.ran
    report = json.loads(report_path.read_text("utf-8"))
    assert report["result"] == "FAIL"
    assert report["failed_step"] == "verify"
    assert report["steps"][-1]["detail"] == "broken"


def test_gate_report_schema(tmp_path: Path) -> None:
    for fail in ("", "images", "golden_rebuild"):
        path = tmp_path / f"{fail or 'pass'}.json"
        l00.run_gate(FakeSteps(fail=fail), path, head="0" * 64)
        jsonschema.Draft202012Validator(l00.REPORT_SCHEMA).validate(
            json.loads(path.read_text("utf-8"))
        )
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.Draft202012Validator(l00.REPORT_SCHEMA).validate({"result": "MAYBE"})


def test_gate_report_holds_no_absolute_path(tmp_path: Path) -> None:
    path = tmp_path / "r.json"
    l00.run_gate(FakeSteps(), path, head="abc")
    text = path.read_text("utf-8")
    assert str(tmp_path) not in text
    assert str(l00.ROOT) not in text


def test_gate_reads_dataset_sha_from_run_json_and_source_run(tmp_path: Path) -> None:
    (tmp_path / "run.json").write_text('{"dataset_sha256": "aa"}', "utf-8")
    (tmp_path / "source_run.json").write_text('{"run": {"dataset_sha256": "aa"}}', "utf-8")
    assert l00.dataset_sha(tmp_path / "run.json") == "aa"
    assert l00.dataset_sha(tmp_path / "source_run.json") == "aa"


def test_gate_golden_validate_without_a_summary_fails() -> None:
    assert not l00.check_golden_validate(Outcome(0, "OK\n", 1)).passed


def test_gate_console_survives_unicode_on_a_cp1252_stream() -> None:
    """Windows gives a redirected stdout cp1252; import-linter prints box drawing."""
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252", newline="\n")
    with pytest.raises(UnicodeEncodeError):
        stream.write("\u2500\u2502 contracts")
    l00.utf8_console(stream)
    stream.write("\u2500\u2502 contracts\n")
    stream.flush()
    assert raw.getvalue().endswith("\u2500\u2502 contracts\n".encode())
