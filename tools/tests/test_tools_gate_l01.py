"""gate-L01 (plan Task 11): phases, step checks, stop-at-first-failure and the report.

The real steps need the L01 stack for many minutes; these tests drive the gate with fake
steps and fake outputs, so they check its logic in milliseconds. The real run is
`make gate-L01 PHASE=1`.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import jsonschema
import pytest

from tools.gates import l01, l01_drive, l01_offline
from tools.gates.l00 import Outcome, StepResult

DIGEST = "ab" * 32


def said(value: object, code: int = 0, before: str = "noise\n") -> Outcome:
    return Outcome(code, before + l01.SUMMARY_TAG + json.dumps(value) + "\n", 1_000)


def sealed(**change: object) -> dict[str, object]:
    found: dict[str, object] = {
        "state": "SEALED",
        "completeness": "COMPLETE",
        "manifest_sha256": DIGEST,
        "reason": "",
        "records": l01.SLICE_LINES,
        "batch_exit": 0,
        "batch_verdict": "VERIFIED",
        "record_exit": 0,
        "record_verdict": "VERIFIED",
    }
    return found | change


def negatives(**change: object) -> dict[str, object]:
    found: dict[str, object] = {
        "drop_row": {"state": "HELD", "completeness": "INCOMPLETE", "records": 1999},
        "no_totals": {"state": "HELD", "completeness": "UNPROVABLE", "records": 2000},
        "unknown_period": {"state": "FAILED", "reason": "CLOSE_NOT_CONFIRMED", "records": 0},
        "open_period": {"state": "FAILED", "reason": "CLOSE_NOT_CONFIRMED", "records": 0},
        "wrong_epoch": {"state": "FAILED", "reason": "CLOSE_NOT_CONFIRMED", "records": 0},
        "flipped_byte": {
            "exit": 1,
            "verdict": "FAILED",
            "reason": "OBJECT_MISMATCH",
            "batch_named": True,
        },
    }
    return found | change


# ---------------------------------------------------------------- phases


def test_phase_1_runs_the_seven_steps_of_the_plan() -> None:
    assert l01.steps_for("1") == (
        [1],
        ("images", "stack", "check", "conformance", "slice", "negative", "clean_verify"),
    )


def test_all_runs_every_phase_built_so_far() -> None:
    assert l01.steps_for("all") == ([1], l01.PHASES[1])


@pytest.mark.parametrize("phase", ["2", "6"])
def test_a_phase_with_no_gate_yet_is_refused(phase: str) -> None:
    with pytest.raises(KeyError):
        l01.steps_for(phase)


# ---------------------------------------------------------------- step checks


def test_images_names_make_pull_l01() -> None:
    def inspect(argv: Sequence[str]) -> Outcome:
        return Outcome(0 if argv[-1] == "a@sha256:1" else 1, "", 1)

    missing = l01.check_images(["a@sha256:1", "b@sha256:2"], inspect)
    assert not missing.passed
    assert "run `make pull-L01`: b@sha256:2" in missing.detail
    assert l01.check_images(["a@sha256:1"], inspect).numbers == {"images": 1}


def test_check_needs_every_command_to_exit_0() -> None:
    assert l01.check_commands(Outcome(0, "", 1), "the checks").passed
    failed = l01.check_commands(Outcome(2, "", 1), "the checks")
    assert (failed.passed, failed.detail) == (False, "the checks exited 2")


def test_summary_is_the_last_tagged_line() -> None:
    output = f'{l01.SUMMARY_TAG}{{"n": 1}}\nlog\n{l01.SUMMARY_TAG}{{"n": 2}}\n'
    assert l01.summary(output) == {"n": 2}
    assert l01.summary("no summary\n") is None
    assert l01.summary(f"{l01.SUMMARY_TAG}not json\n") is None
    assert l01.summary(f"{l01.SUMMARY_TAG}[1, 2]\n") is None


def test_conformance_counts_every_record_of_the_slice() -> None:
    passed = l01.check_conformance(said({"conformance": "PASS", "records": {"gl": 20_000}}))
    assert passed.passed
    assert passed.numbers == {"records_gl": 20_000}
    short = l01.check_conformance(said({"conformance": "PASS", "records": {"gl": 19_999}}))
    assert not short.passed
    assert short.detail == "the connector read 19999 records"


@pytest.mark.parametrize(
    "outcome",
    [
        said({"conformance": "FAIL", "reason": "CONNECTOR_NONCONFORMANT"}, code=1),
        said({"conformance": "PASS", "records": {"gl": 20_000}}, code=1),
        said({"conformance": "PASS"}),
        Outcome(1, "Traceback\n", 1),
    ],
)
def test_conformance_fails_without_a_clean_pass(outcome: Outcome) -> None:
    assert not l01.check_conformance(outcome).passed


def test_slice_passes_sealed_complete_and_verified() -> None:
    found = l01.check_slice(said(sealed()))
    assert found.passed
    assert found.detail == ""
    assert found.numbers == {
        "state": "SEALED",
        "completeness": "COMPLETE",
        "records": l01.SLICE_LINES,
        "manifest_sha256": DIGEST,
        "batch_verdict": "VERIFIED",
        "record_verdict": "VERIFIED",
    }


@pytest.mark.parametrize(
    ("change", "detail"),
    [
        ({"state": "HELD"}, "state 'HELD', not 'SEALED'"),
        ({"completeness": "INCOMPLETE"}, "completeness 'INCOMPLETE', not 'COMPLETE'"),
        ({"records": 19_999}, "records 19999, not 20000"),
        ({"manifest_sha256": ""}, "no manifest digest"),
        ({"batch_verdict": "FAILED", "batch_exit": 1}, "lpi-verify batch: FAILED"),
        ({"record_exit": 2}, "lpi-verify record: VERIFIED"),
    ],
)
def test_slice_fails_on_any_shortfall(change: dict[str, object], detail: str) -> None:
    found = l01.check_slice(said(sealed(**change)))
    assert not found.passed
    assert detail in found.detail


def test_slice_needs_a_summary_and_exit_0() -> None:
    assert l01.check_slice(Outcome(1, "boom\n", 1)).detail == "no summary line (exit 1)"
    failed = l01.check_slice(said(sealed(), code=1))
    assert "the driver exited 1" in failed.detail


def test_negative_passes_when_every_defect_is_caught() -> None:
    found = l01.check_negative(said(negatives()))
    assert found.passed
    assert found.numbers["drop_row_completeness"] == "INCOMPLETE"
    assert found.numbers["no_totals_completeness"] == "UNPROVABLE"
    assert found.numbers["flipped_byte_reason"] == "OBJECT_MISMATCH"
    for case in ("unknown_period", "open_period", "wrong_epoch"):
        assert found.numbers[f"{case}_reason"] == "CLOSE_NOT_CONFIRMED"


@pytest.mark.parametrize(
    "change",
    [
        {"drop_row": {"state": "SEALED", "completeness": "COMPLETE"}},
        {"no_totals": {"state": "HELD", "completeness": "INCOMPLETE"}},
        {"no_totals": "not a run"},
        {"unknown_period": {"state": "SEALED", "completeness": "COMPLETE", "reason": ""}},
        {"open_period": {"state": "FAILED", "reason": "SOURCE_TIMEOUT"}},
        {"wrong_epoch": None},
        {"flipped_byte": {"exit": 0, "verdict": "VERIFIED", "batch_named": False}},
        {"flipped_byte": {"exit": 1, "verdict": "FAILED", "batch_named": False}},
        {"flipped_byte": None},
    ],
)
def test_negative_fails_when_a_defect_is_missed(change: dict[str, object]) -> None:
    assert not l01.check_negative(said(negatives(**change))).passed


def test_negative_needs_a_summary_and_exit_0() -> None:
    assert not l01.check_negative(Outcome(0, "", 1)).passed
    assert "the driver exited 3" in l01.check_negative(said(negatives(), code=3)).detail


NOTICE = l01_offline.OFFLINE_NOTICE


@pytest.mark.parametrize(
    ("output", "code", "passed", "detail"),
    [
        (NOTICE + '{"verdict": "VERIFIED"}\n', 0, True, ""),
        ('{"verdict": "VERIFIED"}\n', 0, False, "the offline hook was not installed"),
        (NOTICE + '{"verdict": "FAILED"}\n', 1, False, "lpi-verify offline: FAILED (exit 1)"),
        (NOTICE + "{not json\n", 0, False, "lpi-verify offline: None (exit 0)"),
        (NOTICE, 1, False, "lpi-verify offline: None (exit 1)"),
    ],
)
def test_clean_verify(output: str, code: int, passed: bool, detail: str) -> None:
    found = l01.check_clean_verify(Outcome(code, output, 1), NOTICE)
    assert (found.passed, found.detail) == (passed, detail)


# ---------------------------------------------------------------- the whole gate


class FakeSteps:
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


def gate(steps: FakeSteps, path: Path) -> int:
    phases, names = l01.steps_for("1")
    return l01.run_gate(steps, path, head="abc", phases=phases, names=names)


def test_gate_runs_every_step_in_order_and_writes_the_report(tmp_path: Path) -> None:
    steps = FakeSteps()
    assert gate(steps, tmp_path / "L01-report.json") == 0
    assert steps.ran == list(l01.PHASES[1])
    report = json.loads((tmp_path / "L01-report.json").read_text("utf-8"))
    assert (report["result"], report["phases"], report["failed_step"]) == ("PASS", [1], None)


def test_gate_stops_at_the_first_failure(tmp_path: Path) -> None:
    steps = FakeSteps(fail="slice")
    assert gate(steps, tmp_path / "r.json") == 1
    assert steps.ran[-1] == "slice"
    assert "negative" not in steps.ran
    report = json.loads((tmp_path / "r.json").read_text("utf-8"))
    assert (report["result"], report["failed_step"]) == ("FAIL", "slice")
    assert report["steps"][-1]["detail"] == "broken"


def test_gate_report_schema(tmp_path: Path) -> None:
    validator = jsonschema.Draft202012Validator(l01.REPORT_SCHEMA)
    for fail in ("", "images", "clean_verify"):
        path = tmp_path / f"{fail or 'pass'}.json"
        gate(FakeSteps(fail=fail), path)
        validator.validate(json.loads(path.read_text("utf-8")))
    with pytest.raises(jsonschema.ValidationError):
        validator.validate({"result": "MAYBE"})


def test_gate_report_holds_no_absolute_path(tmp_path: Path) -> None:
    gate(FakeSteps(), tmp_path / "r.json")
    text = (tmp_path / "r.json").read_text("utf-8")
    assert str(tmp_path) not in text
    assert str(l01.ROOT) not in text


# ---------------------------------------------------------------- helpers of the drivers


def test_flip_one_byte_changes_exactly_one_byte_of_a_copy(tmp_path: Path) -> None:
    source = tmp_path / "landing"
    (source / "objects" / "a").mkdir(parents=True)
    (source / "objects" / "a" / "0").write_bytes(b"\x00\x01\x02")
    (source / "objects" / "b").write_bytes(b"\x07")
    copied = l01.copy_landing(source, tmp_path / "flipped")
    assert l01.copy_landing(source, tmp_path / "flipped") == copied  # replaced, not merged
    victim = l01.flip_one_byte(copied)
    assert victim == copied / "objects" / "a" / "0"
    assert victim.read_bytes() == b"\x00\x01\x03"
    assert (source / "objects" / "a" / "0").read_bytes() == b"\x00\x01\x02"


def test_write_summary_is_one_tagged_line() -> None:
    class Stream(list[str]):
        def write(self, text: str) -> int:
            self.append(text)
            return len(text)

        def flush(self) -> None:
            return None

    stream = Stream()
    l01.write_summary(stream, {"b": 1, "a": "x"})  # type: ignore[arg-type]
    assert stream == [l01.SUMMARY_TAG + '{"a": "x", "b": 1}\n']
    assert l01.summary("".join(stream)) == {"a": "x", "b": 1}


def test_drivers_only_ever_clear_their_own_directory(tmp_path: Path) -> None:
    made = l01_drive.fresh(l01.WORK / "slice", root=tmp_path)
    (made / "old").write_text("x", "utf-8")
    assert l01_drive.fresh(l01.WORK / "slice", root=tmp_path) == made
    assert list(made.iterdir()) == []
    (tmp_path / "keep").mkdir()
    for outside in (Path("keep"), l01.WORK / ".." / "elsewhere", l01.OUT):
        with pytest.raises(ValueError, match="is outside"):
            l01_drive.fresh(outside, root=tmp_path)
    assert (tmp_path / "keep").is_dir()


# ---------------------------------------------------------------- offline verification


@pytest.mark.parametrize(
    "event", ["socket.connect", "socket.getaddrinfo", "subprocess.Popen", "os.system"]
)
def test_offline_hook_refuses_the_network_and_new_processes(event: str) -> None:
    with pytest.raises(PermissionError, match=f"offline: {event} refused"):
        l01_offline.refuse_network(event, ())


@pytest.mark.parametrize("event", ["open", "import", "os.listdir"])
def test_offline_hook_lets_file_reads_through(event: str) -> None:
    l01_offline.refuse_network(event, ())


def test_offline_script_announces_the_hook_and_keeps_lpi_verify_exit_codes(
    tmp_path: Path,
) -> None:
    script = l01.ROOT / "tools" / "gates" / "l01_offline.py"
    argv = [sys.executable, "-I", str(script), "record", str(tmp_path / "absent.json")]
    done = subprocess.run(
        [*argv, "--trust-key", "0" * 64], capture_output=True, text=True, check=False, timeout=60
    )
    assert l01_offline.OFFLINE_NOTICE in done.stderr
    assert done.returncode == 2
    assert json.loads(done.stdout)["verdict"] == "REFUSED"


def test_offline_script_cannot_open_a_socket(tmp_path: Path) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import runpy, sys\n"
        f"sys.argv = [{str(l01.ROOT / 'tools' / 'gates' / 'l01_offline.py')!r}]\n"
        "module = runpy.run_path(sys.argv[0])\n"
        "sys.addaudithook(module['refuse_network'])\n"
        "import socket\n"
        "try:\n"
        "    socket.create_connection(('127.0.0.1', 9), timeout=1)\n"
        "except PermissionError as refused:\n"
        "    print(refused)\n",
        encoding="utf-8",
    )
    done = subprocess.run(
        [sys.executable, "-I", str(probe)], capture_output=True, text=True, check=False, timeout=60
    )
    assert done.stdout.startswith("offline: socket."), done.stdout + done.stderr


def test_command_line_names_the_phase_and_the_drivers() -> None:
    assert l01.parser().parse_args(["gate"]).phase == "all"
    assert l01.parser().parse_args(["gate", "--phase", "1"]).phase == "1"
    assert l01.parser().parse_args(["slice", "--out", "x"]).out == Path("x")
    negative = l01.parser().parse_args(["negative", "--slice", "a", "--out", "b"])
    assert (negative.slice, negative.out) == (Path("a"), Path("b"))
    for wrong in (["gate", "--phase", "7"], [], ["slice"]):
        with pytest.raises(SystemExit):
            l01.parser().parse_args(wrong)


def test_a_driver_run_is_named_by_identifiers_only() -> None:
    first, second = l01_drive.run_ref(), l01_drive.run_ref()
    assert first.tenant_id != second.tenant_id
    assert first.run_id != second.run_id
    assert (first.legal_entity, first.period, first.close_epoch) == ("SIM-ENT-A", "2026-01", 1)
    assert first.valid_from == "2026-01-31T18:30:00.000000Z"
    assert all(" " not in str(value) for value in vars(first).values())
