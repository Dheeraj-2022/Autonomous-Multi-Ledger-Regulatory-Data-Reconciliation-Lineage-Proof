"""tools.audit: Python (pip-audit over the hashed lockfile export) and JS (pnpm) audits."""

from __future__ import annotations

import ast
import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from ledgerproof.core.clock import FixedClock, SystemClock
from tools import audit

ROOT = Path(__file__).resolve().parents[2]
NO_WAIVERS = ROOT / "tools" / "tests" / "absent-audit-waivers.json"  # isolates main() tests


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
    assert audit.main([], root=ROOT, runner=runner, which=which, waivers=NO_WAIVERS) == 0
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
    assert audit.main([], root=ROOT, runner=runner, which=which, waivers=NO_WAIVERS) == 1
    assert len(runner.calls) == 3  # a Python finding does not hide JavaScript findings
    assert summary in capsys.readouterr().out


def test_main_stops_when_the_export_fails(capsys: pytest.CaptureFixture[str]) -> None:
    runner = FakeRunner({"export": 2})
    assert audit.main([], root=ROOT, runner=runner, which=which, waivers=NO_WAIVERS) == 1
    assert len(runner.calls) == 1
    assert "uv export failed" in capsys.readouterr().err


@pytest.mark.parametrize("missing", ["uv", "pnpm"])
def test_main_requires_uv_and_pnpm(missing: str, capsys: pytest.CaptureFixture[str]) -> None:
    runner = FakeRunner()

    def partial(name: str) -> str | None:
        return None if name == missing else which(name)

    assert audit.main([], root=ROOT, runner=runner, which=partial, waivers=NO_WAIVERS) == 2
    assert runner.calls == []
    assert f"{missing} not found" in capsys.readouterr().err


def test_main_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert audit.main(["--fix"]) == 2
    assert "usage" in capsys.readouterr().err


def test_default_runner_returns_the_exit_code(tmp_path: Path) -> None:
    assert audit.run([sys.executable, "-c", "raise SystemExit(3)"], tmp_path) == 3


# --- waivers: a reviewed, time-boxed exception for an advisory with no fix yet ---------

TODAY = date(2026, 12, 22)
CLOCK = FixedClock(datetime(2026, 12, 22, 23, 59, tzinfo=UTC))


def waiver(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "CVE-2026-137940",
        "package": "pillow",
        "version": "13.0.0",
        "reason": "ImageMath is never imported; inputs are self-generated.",
        "approved": "2026-12-22",
        "expires": "2027-01-31",
    }
    base.update(overrides)
    return base


def write_waivers(tmp_path: Path, waivers: list[dict[str, object]]) -> Path:
    path = tmp_path / "audit-waivers.json"
    path.write_text(
        json.dumps({"schema": "audit-waivers.v1", "waivers": waivers}), encoding="utf-8"
    )
    return path


def test_pip_audit_argv_ignores_only_the_given_ids(tmp_path: Path) -> None:
    argv = audit.pip_audit_argv(tmp_path / "r.txt", ["CVE-1", "GHSA-x"])
    assert argv[-4:] == ["--ignore-vuln", "CVE-1", "--ignore-vuln", "GHSA-x"]
    assert "--ignore-vuln" not in audit.pip_audit_argv(tmp_path / "r.txt")


def test_load_waivers_accepts_a_valid_unexpired_waiver(tmp_path: Path) -> None:
    [w] = audit.load_waivers(write_waivers(tmp_path, [waiver()]), TODAY)
    assert (w.id, w.package, w.version, w.expires) == (
        "CVE-2026-137940",
        "pillow",
        "13.0.0",
        date(2027, 1, 31),
    )


def test_load_waivers_missing_file_means_no_waivers(tmp_path: Path) -> None:
    assert audit.load_waivers(tmp_path / "absent.json", TODAY) == []


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        (waiver(expires="2026-12-21"), "expired"),
        (waiver(expires="2026-12-22"), "expired"),  # the expiry day itself is not covered
        (waiver(expires="2027-03-23"), "more than 90 days"),
        (waiver(reason="  "), "reason"),
        (waiver(approved="2026-12-23"), "approved in the future"),
        (waiver(expires="soon"), "date"),
        ({k: v for k, v in waiver().items() if k != "package"}, "package"),
        (waiver(extra="x"), "unknown field"),
    ],
)
def test_load_waivers_rejects_bad_waivers(
    tmp_path: Path, bad: dict[str, object], message: str
) -> None:
    with pytest.raises(audit.WaiverError, match=message):
        audit.load_waivers(write_waivers(tmp_path, [bad]), TODAY)


def test_load_waivers_rejects_a_wrong_schema(tmp_path: Path) -> None:
    path = tmp_path / "w.json"
    path.write_text(json.dumps({"schema": "v0", "waivers": []}), encoding="utf-8")
    with pytest.raises(audit.WaiverError, match="schema"):
        audit.load_waivers(path, TODAY)


@pytest.mark.parametrize(
    ("doc", "message"),
    [
        ({"schema": "audit-waivers.v1", "waivers": {}}, "must be a list"),
        ({"schema": "audit-waivers.v1", "waivers": ["CVE-1"]}, "must be an object"),
    ],
)
def test_load_waivers_rejects_a_malformed_list(
    tmp_path: Path, doc: dict[str, object], message: str
) -> None:
    path = tmp_path / "w.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(audit.WaiverError, match=message):
        audit.load_waivers(path, TODAY)


def test_main_fails_on_unparseable_waivers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "w.json"
    path.write_text("{not json", encoding="utf-8")
    runner = FakeRunner()
    assert audit.main([], root=ROOT, runner=runner, which=which, waivers=path, clock=CLOCK) == 1
    assert runner.calls == []
    assert capsys.readouterr().err.startswith("audit: ")


def test_load_waivers_rejects_duplicate_ids(tmp_path: Path) -> None:
    with pytest.raises(audit.WaiverError, match="duplicate"):
        audit.load_waivers(write_waivers(tmp_path, [waiver(), waiver()]), TODAY)


def test_main_passes_live_waivers_to_pip_audit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class LockedPillow(FakeRunner):
        def __call__(self, argv: list[str], cwd: Path) -> int:
            code = super().__call__(argv, cwd)
            if "export" in argv:
                out = Path(argv[argv.index("--output-file") + 1])
                out.write_text("Pillow==13.0.0 \\\n    --hash=sha256:00\n", encoding="utf-8")
            return code

    runner = LockedPillow()
    path = write_waivers(tmp_path, [waiver()])
    assert audit.main([], root=ROOT, runner=runner, which=which, waivers=path, clock=CLOCK) == 0
    assert runner.calls[1][-2:] == ["--ignore-vuln", "CVE-2026-137940"]
    out = capsys.readouterr().out
    assert "waived CVE-2026-137940 (pillow 13.0.0) until 2027-01-31" in out


def test_main_fails_a_stale_waiver_when_the_version_is_no_longer_locked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = FakeRunner()  # exports pkg==1.0 only: pillow 13.0.0 is gone
    path = write_waivers(tmp_path, [waiver()])
    assert audit.main([], root=ROOT, runner=runner, which=which, waivers=path, clock=CLOCK) == 1
    assert "stale waiver CVE-2026-137940: pillow 13.0.0 is no longer locked" in (
        capsys.readouterr().err
    )
    assert len(runner.calls) == 3  # every audit still runs


def test_main_fails_on_an_invalid_waiver_file_before_auditing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = FakeRunner()
    path = write_waivers(tmp_path, [waiver(expires="2026-01-01")])
    assert audit.main([], root=ROOT, runner=runner, which=which, waivers=path, clock=CLOCK) == 1
    assert runner.calls == []
    assert "expired" in capsys.readouterr().err


def test_checked_in_waivers_are_valid_today() -> None:
    # Fails the day a waiver expires: renew it with a reason, or bump the package.
    for w in audit.load_waivers(audit.WAIVERS, SystemClock().now().date()):
        assert w.package == "pillow"


def _names_imagemath(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            names = {a.name for a in node.names}
            if module.startswith("PIL") and (module.endswith("ImageMath") or "ImageMath" in names):
                return True
        if isinstance(node, ast.Import) and any("ImageMath" in a.name for a in node.names):
            return True
        if isinstance(node, ast.Attribute) and node.attr == "ImageMath":
            return True
    return False


def test_imagemath_detector_sees_every_form() -> None:
    for src in (
        "from PIL import ImageMath",
        "from PIL import Image, ImageMath as M",
        "from PIL.ImageMath import lambda_eval",
        "import PIL.ImageMath",
        "import PIL\nPIL.ImageMath.lambda_eval",
    ):
        assert _names_imagemath(ast.parse(src)), src
    assert not _names_imagemath(ast.parse("from PIL import Image, ImageDraw"))


def test_no_source_uses_pil_imagemath() -> None:
    # The pillow waiver (CVE-2026-137940) holds only while ImageMath is unused.
    sources = [
        p
        for p in ROOT.glob("**/src/**/*.py")
        if not any(part in {".venv", "node_modules"} for part in p.parts)
    ]
    assert sources
    offenders = [
        str(p.relative_to(ROOT))
        for p in sources
        if _names_imagemath(ast.parse(p.read_text(encoding="utf-8")))
    ]
    assert offenders == []
