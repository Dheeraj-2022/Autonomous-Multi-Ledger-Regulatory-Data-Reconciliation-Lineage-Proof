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
