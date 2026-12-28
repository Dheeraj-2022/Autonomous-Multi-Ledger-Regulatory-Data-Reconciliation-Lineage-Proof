"""Coverage gate: >= 90 % overall (lines + branches) and 100 % on money/hash/oracle paths."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools import coverage_gate

STRICT = "libs/core/src/ledgerproof/core/money.py"


def _file(
    statements: int, covered: int, branches: int = 0, covered_br: int = 0
) -> dict[str, object]:
    return {
        "summary": {
            "num_statements": statements,
            "covered_lines": covered,
            "num_branches": branches,
            "covered_branches": covered_br,
        }
    }


def _report(files: dict[str, dict[str, object]]) -> dict[str, object]:
    return {"files": files}


def _exists_all(_path: str) -> bool:
    return True


def test_passes_when_total_and_strict_files_meet_thresholds() -> None:
    report = _report({STRICT: _file(10, 10, 4, 4), "tools/x.py": _file(10, 8)})
    assert coverage_gate.evaluate(report, strict=(STRICT,), exists=_exists_all) == []


def test_fails_below_90_total() -> None:
    report = _report({"tools/x.py": _file(100, 89)})
    failures = coverage_gate.evaluate(report, strict=(), exists=_exists_all)
    assert failures == ["total coverage 89/100 lines+branches is below 90%"]


def test_exactly_90_passes() -> None:
    report = _report({"tools/x.py": _file(100, 90)})
    assert coverage_gate.evaluate(report, strict=(), exists=_exists_all) == []


def test_fails_strict_file_at_99_lines() -> None:
    report = _report({STRICT: _file(100, 99)})
    failures = coverage_gate.evaluate(report, strict=(STRICT,), exists=_exists_all)
    assert any(STRICT in f and "lines 99/100" in f for f in failures)


def test_fails_strict_file_missing_a_branch() -> None:
    report = _report({STRICT: _file(10, 10, 4, 3)})
    failures = coverage_gate.evaluate(report, strict=(STRICT,), exists=_exists_all)
    assert any("branches 3/4" in f for f in failures)


def test_strict_file_on_disk_but_absent_from_report_fails() -> None:
    failures = coverage_gate.evaluate(_report({}), strict=(STRICT,), exists=_exists_all)
    assert failures == [f"{STRICT}: exists but has no coverage data (never imported by tests)"]


def test_strict_file_not_yet_written_is_ignored() -> None:
    assert coverage_gate.evaluate(_report({}), strict=(STRICT,), exists=lambda _p: False) == []


def test_windows_separators_are_normalised() -> None:
    report = _report({STRICT.replace("/", "\\"): _file(10, 9)})
    failures = coverage_gate.evaluate(report, strict=(STRICT,), exists=_exists_all)
    assert any(STRICT in f for f in failures)


def test_strict_only_ignores_total() -> None:
    report = _report({STRICT: _file(10, 10), "tools/x.py": _file(100, 1)})
    assert (
        coverage_gate.evaluate(report, strict=(STRICT,), strict_only=True, exists=_exists_all) == []
    )


def test_main_fails_when_existing_strict_file_is_missing_from_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "coverage.json"
    path.write_text(json.dumps(_report({"tools/x.py": _file(10, 10)})), encoding="utf-8")
    assert coverage_gate.main(["--report", str(path)]) == 1
    assert "money.py: exists but has no coverage data" in capsys.readouterr().out


def test_default_strict_set_names_money_hash_and_oracle_paths() -> None:
    names = {Path(p).name for p in coverage_gate.STRICT_FILES}
    assert {
        "money.py",
        "currency.py",
        "canonical.py",
        "hashing.py",
        "fees.py",
        "checks.py",
    } <= names
    # Policy paths (CLAUDE.md section 6): the golden verdict rule and its FX conversion.
    assert "libs/testing/src/ledgerproof/testing/golden/labeling.py" in coverage_gate.STRICT_FILES
    # ADR-0006: the API's exact-money formatter and run.v1 integrity hashing.
    assert "services/api/src/ledgerproof/api/readers/money.py" in coverage_gate.STRICT_FILES
    assert "services/api/src/ledgerproof/api/readers/integrity.py" in coverage_gate.STRICT_FILES


def test_main_reads_report_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(coverage_gate, "STRICT_FILES", ())
    path = tmp_path / "coverage.json"
    path.write_text(json.dumps(_report({"tools/x.py": _file(10, 5)})), encoding="utf-8")
    assert coverage_gate.main(["--report", str(path)]) == 1
    assert "below 90%" in capsys.readouterr().out
    path.write_text(json.dumps(_report({"tools/x.py": _file(10, 10)})), encoding="utf-8")
    assert coverage_gate.main(["--report", str(path)]) == 0


def test_main_missing_report_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert coverage_gate.main(["--report", str(tmp_path / "nope.json")]) == 2
    assert "not found" in capsys.readouterr().err


PKG = "services/ingestion/src/ledgerproof/ingestion"
CONNECTOR = f"{PKG}/connectors/postgres.py"
OBJECTS = f"{PKG}/store/objects.py"


def _listed(entry: str) -> list[str]:
    """A repository holding one file in the listed directory and each listed file."""
    return [f"{entry}postgres.py"] if entry.endswith("/") else [entry]


def test_stack_only_modules_are_counted_by_gate_l01() -> None:
    report = _report({"tools/x.py": _file(10, 10), CONNECTOR: _file(100, 0), OBJECTS: _file(10, 0)})
    # `make test` has no L01 stack: the stack-only modules do not count against its total.
    assert coverage_gate.evaluate(report, strict=(), exists=_exists_all) == []
    # gate-L01 runs every L01 test together and holds each of those modules to 90 %.
    stack_only = (f"{PKG}/connectors/", OBJECTS)
    failures = coverage_gate.evaluate_stack_only(report, stack_only=stack_only, files=_listed)
    assert failures == [
        f"{CONNECTOR}: stack-only module at 0/100 lines+branches is below 90%",
        f"{OBJECTS}: stack-only module at 0/10 lines+branches is below 90%",
    ]
    covered = _report({CONNECTOR: _file(8, 7, 2, 2), OBJECTS: _file(10, 9)})
    assert coverage_gate.evaluate_stack_only(covered, stack_only=stack_only, files=_listed) == []


def test_a_well_covered_stack_only_module_cannot_hide_another() -> None:
    report = _report({CONNECTOR: _file(1000, 1000), OBJECTS: _file(10, 8)})
    failures = coverage_gate.evaluate_stack_only(
        report, stack_only=(CONNECTOR, OBJECTS), files=_listed
    )
    assert failures == [f"{OBJECTS}: stack-only module at 8/10 lines+branches is below 90%"]


def test_stack_only_module_on_disk_but_absent_from_report_fails() -> None:
    failures = coverage_gate.evaluate_stack_only(_report({}), stack_only=(OBJECTS,), files=_listed)
    assert failures == [f"{OBJECTS}: exists but has no coverage data (never imported by tests)"]


def test_stack_only_module_not_yet_written_is_ignored() -> None:
    assert (
        coverage_gate.evaluate_stack_only(
            _report({}), stack_only=(OBJECTS, f"{PKG}/connectors/"), files=lambda _e: []
        )
        == []
    )


def test_stack_only_list_names_the_modules_that_need_the_l01_stack() -> None:
    assert set(coverage_gate.STACK_ONLY) >= {
        f"{PKG}/connectors/",
        f"{PKG}/store/metadata.py",
        OBJECTS,
        f"{PKG}/store/migrate.py",
    }


def test_no_strict_file_is_on_the_stack_only_list() -> None:
    assert [
        rel
        for rel in coverage_gate.STRICT_FILES
        if coverage_gate.is_stack_only(rel, coverage_gate.STACK_ONLY)
    ] == []


@pytest.mark.parametrize("entry", [OBJECTS, f"{PKG}/store/"])
def test_a_strict_module_listed_as_stack_only_fails_both_gates(entry: str) -> None:
    report = _report({OBJECTS: _file(10, 10)})
    expected = f"{OBJECTS}: a strict module cannot be on the stack-only list"
    assert expected in coverage_gate.evaluate(
        report, strict=(OBJECTS,), stack_only=(entry,), exists=_exists_all
    )
    assert expected in coverage_gate.evaluate_stack_only(
        report, strict=(OBJECTS,), stack_only=(entry,), files=lambda _e: []
    )


def test_stack_only_files_lists_a_directory_and_a_file_that_exist() -> None:
    assert coverage_gate.stack_only_files("tools/gates/") == [
        "tools/gates/__init__.py",
        "tools/gates/l00.py",
        "tools/gates/l01.py",
        "tools/gates/l01_drive.py",
        "tools/gates/l01_offline.py",
    ]
    assert coverage_gate.stack_only_files("tools/coverage_gate.py") == ["tools/coverage_gate.py"]
    assert coverage_gate.stack_only_files("tools/nope.py") == []
    assert coverage_gate.stack_only_files("tools/nope/") == []


def test_main_reports_stack_only_modules_without_counting_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(coverage_gate, "STRICT_FILES", ())
    path = tmp_path / "coverage.json"
    path.write_text(
        json.dumps(_report({"tools/x.py": _file(10, 10), OBJECTS: _file(100, 3)})), encoding="utf-8"
    )
    assert coverage_gate.main(["--report", str(path)]) == 0
    assert f"not counted here (gate-L01): {OBJECTS} 3/100" in capsys.readouterr().out


def test_main_stack_only_holds_each_stack_only_module_to_90(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """gate-L01's step: the report of every L01 test, run together, against STACK_ONLY."""
    monkeypatch.setattr(coverage_gate, "STRICT_FILES", ())
    monkeypatch.setattr(coverage_gate, "STACK_ONLY", (OBJECTS,))
    path = tmp_path / "coverage.json"
    low = _report({"tools/x.py": _file(10, 0), OBJECTS: _file(100, 89)})
    path.write_text(json.dumps(low), encoding="utf-8")
    assert coverage_gate.main(["--report", str(path), "--stack-only"]) == 1
    assert f"{OBJECTS}: stack-only module at 89/100" in capsys.readouterr().out
    # The total is `make test`'s business: an uncovered module elsewhere does not count here.
    high = _report({"tools/x.py": _file(10, 0), OBJECTS: _file(100, 90)})
    path.write_text(json.dumps(high), encoding="utf-8")
    assert coverage_gate.main(["--report", str(path), "--stack-only"]) == 0
    assert "stack-only modules at >= 90%" in capsys.readouterr().out


def test_main_rejects_strict_only_with_stack_only(tmp_path: Path) -> None:
    path = tmp_path / "coverage.json"
    path.write_text(json.dumps(_report({})), encoding="utf-8")
    with pytest.raises(SystemExit) as exited:
        coverage_gate.main(["--report", str(path), "--stack-only", "--strict-only"])
    assert exited.value.code == 2
