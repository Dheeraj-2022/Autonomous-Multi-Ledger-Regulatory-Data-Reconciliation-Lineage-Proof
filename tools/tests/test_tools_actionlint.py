"""tools.actionlint: lint the GitHub workflows in a pinned, offline container."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools import actionlint

ROOT = Path(__file__).resolve().parents[2]

BROKEN = """\
name: broken
on: push
permissions:
  contents: read
jobs:
  build:
    runs-on: ${{ matrix.os }}
    steps:
      - run: echo "${{ github.event.head_commit.message }}"
"""


def test_docker_argv_is_pinned_offline_readonly_and_explicit() -> None:
    files = actionlint.workflow_files(ROOT)
    argv = actionlint.docker_argv(ROOT, files)
    assert argv[:3] == ["docker", "run", "--rm"]
    assert "--network=none" in argv
    assert actionlint.IMAGE.startswith("rhysd/actionlint:")
    assert "@sha256:" in actionlint.IMAGE
    mounts = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
    assert mounts == [f"{ROOT / '.github'}:/repo/.github:ro"]
    assert "-no-color" in argv
    assert argv[-len(files) :] == [f"/repo/.github/workflows/{f.name}" for f in files]


def test_workflow_files_lists_yaml_and_refuses_none(tmp_path: Path) -> None:
    # Every workflow, sorted: ci.yml and the L00 scale proof's scale.yml.
    assert [f.name for f in actionlint.workflow_files(ROOT)] == ["ci.yml", "scale.yml"]
    with pytest.raises(ValueError, match="no workflow files"):
        actionlint.workflow_files(tmp_path)


def test_main_refuses_vacuous_runs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert actionlint.main([], root=tmp_path) == 2
    assert "no workflow files" in capsys.readouterr().err


def test_main_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert actionlint.main(["-fix"]) == 2
    assert "usage" in capsys.readouterr().err


def _workflows(tmp_path: Path, text: str) -> Path:
    root = tmp_path / "a b&c"
    (root / ".github" / "workflows").mkdir(parents=True)
    (root / ".github" / "workflows" / "ci.yaml").write_text(text, encoding="utf-8")
    return root


@pytest.mark.docker
def test_actionlint_rejects_a_broken_workflow(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    assert actionlint.main([], root=_workflows(tmp_path, BROKEN)) == 1
    out = capfd.readouterr().out
    assert 'property "os" is not defined' in out  # matrix used without a matrix
    assert "potentially untrusted" in out  # script injection via the commit message


@pytest.mark.docker
def test_repo_workflows_pass_actionlint() -> None:
    assert actionlint.main([]) == 0
