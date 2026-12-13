"""Tests for the semgrep wrapper and the rules' path scoping.

The full rule-fixture run (`python -m tools.semgrep --test`) and the repo scan run in
`make lint` (and CI job `float-ban`), so they are not duplicated here; each containerised
semgrep run costs ~20 s on Docker Desktop.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tools import semgrep

ROOT = Path(__file__).resolve().parents[2]


def test_docker_argv_is_pinned_offline_readonly_and_minimal() -> None:
    argv = semgrep.docker_argv(ROOT, ["scan"], ["libs", semgrep.RULES_DIR])
    assert argv[:3] == ["docker", "run", "--rm"]
    assert "--network=none" in argv
    image = next(a for a in argv if a.startswith("semgrep/semgrep:"))
    assert len(image.split("@sha256:")[1]) == 64
    volumes = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
    assert volumes == [
        f"{ROOT / 'libs'}:/src/libs:ro",
        f"{ROOT / semgrep.RULES_DIR}:/src/{semgrep.RULES_DIR}:ro",
    ]


def test_scan_args_disable_metrics_and_fail_on_findings() -> None:
    args = semgrep.scan_args(["libs"])
    assert "--metrics=off" in args
    assert "--error" in args
    assert args[-1] == "libs"


def test_scan_targets_never_include_rule_fixtures() -> None:
    assert all(not semgrep.RULES_DIR.startswith(t + "/") for t in semgrep.SCAN_TARGETS)
    assert set(semgrep.present_targets(ROOT)) <= set(semgrep.SCAN_TARGETS)


def test_every_rule_has_fixture_and_vice_versa() -> None:
    names = {rule.stem for rule, _ in semgrep.rule_fixture_pairs(ROOT)}
    assert names == {"lp-float-ban", "lp-no-implicit-round", "lp-no-skip"}


def test_rule_fixture_pairs_refuses_empty_or_unpaired(tmp_path: Path) -> None:
    rules = tmp_path / semgrep.RULES_DIR
    rules.mkdir(parents=True)
    with pytest.raises(ValueError, match="no semgrep rules"):
        semgrep.rule_fixture_pairs(tmp_path)
    (rules / "paired.yaml").write_text("rules: []\n", encoding="utf-8")
    (rules / "paired.py").write_text("x = 1\n", encoding="utf-8")
    (rules / "lonely.yaml").write_text("rules: []\n", encoding="utf-8")
    with pytest.raises(ValueError, match="without fixture"):
        semgrep.rule_fixture_pairs(tmp_path)
    (rules / "lonely.yaml").unlink()
    (rules / "orphan.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="without rule"):
        semgrep.rule_fixture_pairs(tmp_path)


def test_main_refuses_test_mode_without_rules(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / semgrep.RULES_DIR).mkdir(parents=True)
    assert semgrep.main(["--test"], root=tmp_path) == 2
    assert "no semgrep rules" in capsys.readouterr().err


def test_usage_error_on_unknown_flag(capsys: pytest.CaptureFixture[str]) -> None:
    assert semgrep.main(["--bogus"]) == 2
    assert "usage" in capsys.readouterr().err


def _mini_repo(base: Path) -> Path:
    repo = base / "a b&c"  # the reference host's repo path has spaces and '&'
    shutil.copytree(ROOT / semgrep.RULES_DIR, repo / semgrep.RULES_DIR)
    pkg = repo / "libs" / "demo" / "src" / "ledgerproof" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "fees.py").write_text("RATE = 0.018\nRATE_BPS = 180\n", encoding="utf-8")
    (pkg / "ok.py").write_text("from decimal import Decimal\nRATE = Decimal('0.018')\n")
    tests = repo / "libs" / "demo" / "tests"
    tests.mkdir(parents=True)
    (tests / "test_demo.py").write_text("ELAPSED = 1.5\n", encoding="utf-8")
    (repo / "tools" / "tests").mkdir(parents=True)
    (repo / "tools" / "tests" / "test_timing.py").write_text("ELAPSED = 1.5\n", encoding="utf-8")
    return repo


@pytest.mark.docker
def test_rules_scope_to_src_and_skip_tests_tools_and_fixtures(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    targets = semgrep.present_targets(repo)
    argv = semgrep.docker_argv(
        repo, [*semgrep.scan_args(targets), "--json"], [*targets, semgrep.RULES_DIR]
    )
    proc = subprocess.run(argv, check=False, capture_output=True, text=True, encoding="utf-8")
    assert proc.returncode == 1, proc.stderr  # 1 == findings; 7 would be a config error
    hits = {
        (r["check_id"].rsplit(".", 1)[-1], r["path"], r["start"]["line"])
        for r in json.loads(proc.stdout)["results"]
    }
    assert hits == {("lp-float-ban", "libs/demo/src/ledgerproof/demo/fees.py", 1)}


@pytest.mark.docker
def test_main_test_mode_passes_under_space_and_ampersand_path(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    assert semgrep.main(["--test"], root=repo) == 0
