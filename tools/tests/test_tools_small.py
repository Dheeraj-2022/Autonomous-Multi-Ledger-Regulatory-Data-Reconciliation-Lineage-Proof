"""Tests for the small Makefile helper tools: ts, make_help."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools import make_help, ts

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("action", ["typecheck", "lint", "fmt"])
def test_ts_commands_point_at_installed_entrypoints(action: str) -> None:
    for cmd in ts.commands(action):
        script = Path(cmd[1])
        assert script.is_file(), f"{script} missing: run `make bootstrap`"


def test_ts_unknown_action_raises() -> None:
    with pytest.raises(ValueError, match="unknown action"):
        ts.commands("deploy")


def test_ts_main_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert ts.main([]) == 2
    assert "usage" in capsys.readouterr().err


@pytest.mark.parametrize("action", ["typecheck", "lint"])
def test_ts_main_runs_clean_on_workbench(action: str) -> None:
    assert ts.main([action]) == 0


def test_ts_main_propagates_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ts, "commands", lambda _action: [["node", "-e", "process.exit(3)"]])
    assert ts.main(["lint"]) == 3


def test_make_help_lists_documented_targets(capsys: pytest.CaptureFixture[str]) -> None:
    assert make_help.main([str(ROOT / "Makefile")]) == 0
    out = capsys.readouterr().out
    for target in ("up", "down", "check", "test", "fmt", "gate-L00"):
        assert f"  {target} " in out or f"  {target}\t" in out or f"\n  {target}" in out


def test_no_make_target_is_a_placeholder() -> None:
    """Plan Task 16: every L00 target is implemented, so tools.todo is gone."""
    assert "tools.todo" not in (ROOT / "Makefile").read_text("utf-8")
    assert not (ROOT / "tools" / "todo.py").exists()


def test_make_help_parses_targets(tmp_path: Path) -> None:
    mk = tmp_path / "Makefile"
    mk.write_text("a-b: ## does A\n\tcmd\nnohelp:\n\tcmd\n", encoding="utf-8")
    assert make_help.targets(mk) == [("a-b", "does A")]
