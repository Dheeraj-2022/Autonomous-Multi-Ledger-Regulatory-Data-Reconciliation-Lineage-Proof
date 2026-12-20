"""tools.audit: Python (pip-audit over the hashed lockfile export) and JS (pnpm) audits."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tools import audit

ROOT = Path(__file__).resolve().parents[2]


def test_export_argv_is_frozen_complete_and_hashed(tmp_path: Path) -> None:
    out = tmp_path / "req.txt"
    argv = audit.export_argv("uv", out)
    assert argv[:2] == ["uv", "export"]
    for flag in ("--frozen", "--all-packages", "--all-groups", "--no-emit-workspace"):
        assert flag in argv
    assert "--no-hashes" not in argv
    assert argv[argv.index("--format") + 1] == "requirements-txt"
    assert argv[argv.index("--output-file") + 1] == str(out)


def test_pip_audit_argv_is_strict_and_hash_checked(tmp_path: Path) -> None:
    req = tmp_path / "req.txt"
    argv = audit.pip_audit_argv(req)
    assert argv[:3] == [sys.executable, "-m", "pip_audit"]
    for flag in ("--strict", "--disable-pip", "--require-hashes"):
        assert flag in argv
    assert argv[argv.index("--requirement") + 1] == str(req)


def test_pnpm_audit_argv_fails_on_high() -> None:
    assert audit.pnpm_audit_argv("pnpm") == ["pnpm", "audit", "--audit-level", "high"]


class FakeRunner:
    def __init__(self, codes: dict[str, int] | None = None) -> None:
        self.codes = codes or {}
        self.calls: list[list[str]] = []
        self.export_seen: list[Path] = []

    def __call__(self, argv: list[str], cwd: Path) -> int:
        self.calls.append(argv)
        assert cwd == ROOT
        step = "export" if "export" in argv else "pip_audit" if "pip_audit" in argv else "pnpm"
        if step == "export":
            out = Path(argv[argv.index("--output-file") + 1])
            out.write_text("pkg==1.0 \\\n    --hash=sha256:00\n", encoding="utf-8")
            self.export_seen.append(out)
        return self.codes.get(step, 0)


def which(name: str) -> str | None:
    return {"uv": "uv", "pnpm": "pnpm"}.get(name)


def test_main_runs_export_then_both_audits(capsys: pytest.CaptureFixture[str]) -> None:
    runner = FakeRunner()
    assert audit.main([], root=ROOT, runner=runner, which=which) == 0
    assert [c[:2] for c in runner.calls] == [
        ["uv", "export"],
        [sys.executable, "-m"],
        ["pnpm", "audit"],
    ]
    # The export is audited from a temporary file that does not outlive the run.
    [exported] = runner.export_seen
    assert runner.calls[1][runner.calls[1].index("--requirement") + 1] == str(exported)
    assert not exported.exists()
    assert "audit: python OK, javascript OK" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("codes", "summary"),
    [
        ({"pip_audit": 1}, "audit: python FAILED, javascript OK"),
        ({"pnpm": 1}, "audit: python OK, javascript FAILED"),
        ({"pip_audit": 1, "pnpm": 1}, "audit: python FAILED, javascript FAILED"),
    ],
)
def test_main_runs_every_audit_and_fails_if_any_fails(
    codes: dict[str, int], summary: str, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = FakeRunner(codes)
    assert audit.main([], root=ROOT, runner=runner, which=which) == 1
    assert len(runner.calls) == 3  # a Python finding does not hide JavaScript findings
    assert summary in capsys.readouterr().out


def test_main_stops_when_the_export_fails(capsys: pytest.CaptureFixture[str]) -> None:
    runner = FakeRunner({"export": 2})
    assert audit.main([], root=ROOT, runner=runner, which=which) == 1
    assert len(runner.calls) == 1
    assert "uv export failed" in capsys.readouterr().err


@pytest.mark.parametrize("missing", ["uv", "pnpm"])
def test_main_requires_uv_and_pnpm(missing: str, capsys: pytest.CaptureFixture[str]) -> None:
    runner = FakeRunner()

    def partial(name: str) -> str | None:
        return None if name == missing else which(name)

    assert audit.main([], root=ROOT, runner=runner, which=partial) == 2
    assert runner.calls == []
    assert f"{missing} not found" in capsys.readouterr().err


def test_main_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert audit.main(["--fix"]) == 2
    assert "usage" in capsys.readouterr().err


def test_default_runner_returns_the_exit_code(tmp_path: Path) -> None:
    assert audit.run([sys.executable, "-c", "raise SystemExit(3)"], tmp_path) == 3
