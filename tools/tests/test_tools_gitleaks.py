"""tools.gitleaks: full-history secret scan in a pinned, offline container."""

from __future__ import annotations

import re
import secrets
import shutil
import string
import subprocess
import tomllib
from pathlib import Path

import pytest

from tools import gitleaks

ROOT = Path(__file__).resolve().parents[2]


def test_docker_argv_is_pinned_offline_readonly_and_history_only() -> None:
    argv = gitleaks.docker_argv(ROOT)
    assert argv[:3] == ["docker", "run", "--rm"]
    assert "--network=none" in argv
    assert gitleaks.IMAGE.startswith("ghcr.io/gitleaks/gitleaks:v")
    assert "@sha256:" in gitleaks.IMAGE
    assert argv[argv.index(gitleaks.IMAGE) + 1] == "git"  # history, not the working tree
    mounts = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
    assert mounts == [
        f"{ROOT / '.git'}:/repo/.git:ro",
        f"{ROOT / '.gitleaks.toml'}:/repo/.gitleaks.toml:ro",
    ]
    for flag in ("--redact", "--no-banner", "--no-color", "--verbose"):
        assert flag in argv
    assert argv[argv.index("--config") + 1] == "/repo/.gitleaks.toml"
    assert argv[-1] == "/repo"


def test_config_extends_the_default_rules_without_blanket_allowlists() -> None:
    config = tomllib.loads((ROOT / ".gitleaks.toml").read_text(encoding="utf-8"))
    assert config["extend"] == {"useDefault": True}
    assert "allowlist" not in config  # the singular form would escape the check below
    for allowlist in config.get("allowlists", []):
        # Every allowlist names specific files: each path is one anchored, literal, existing file.
        assert allowlist["paths"]
        assert allowlist["condition"] == "AND"  # otherwise a regex alone applies to every file
        for path in allowlist["paths"]:
            name = path.removeprefix("^").removesuffix("$").replace("\\.", ".")
            assert path == f"^{re.escape(name)}$"
            assert (ROOT / name).is_file()


def test_main_refuses_a_root_without_git_history(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".gitleaks.toml").write_text("[extend]\nuseDefault = true\n", encoding="utf-8")
    assert gitleaks.main([], root=tmp_path) == 2
    assert "no .git directory" in capsys.readouterr().err


def test_main_refuses_a_root_without_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".git").mkdir()
    assert gitleaks.main([], root=tmp_path) == 2
    assert ".gitleaks.toml" in capsys.readouterr().err


def test_main_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert gitleaks.main(["--working-tree"]) == 2
    assert "usage" in capsys.readouterr().err


def _git(repo: Path, *args: str) -> None:
    git = shutil.which("git") or "git"
    subprocess.run([git, "-C", str(repo), *args], check=True, capture_output=True)


def _repo_with_commit(tmp_path: Path, content: str) -> Path:
    repo = tmp_path / "a b&c"  # the reference host path has both
    repo.mkdir()
    shutil.copyfile(ROOT / ".gitleaks.toml", repo / ".gitleaks.toml")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "ci@example.invalid")
    _git(repo, "config", "user.name", "ci")
    (repo / "settings.py").write_text(content, encoding="utf-8")
    _git(repo, "add", "settings.py")
    _git(repo, "commit", "-q", "-m", "add settings")
    (repo / "settings.py").write_text("# removed\n", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "remove it again")  # still in history
    return repo


def _planted_aws_key() -> str:
    # Built at run time so no key-shaped literal exists in this repository's history.
    alphabet = string.ascii_uppercase + "234567"
    return "AKIA" + "".join(secrets.choice(alphabet) for _ in range(16))


@pytest.mark.docker
def test_planted_secret_in_history_is_found_and_redacted(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    key = _planted_aws_key()
    repo = _repo_with_commit(tmp_path, f'AWS_ACCESS_KEY_ID = "{key}"\n')
    assert gitleaks.main([], root=repo) == 1
    out, err = capfd.readouterr()
    assert "leaks found: 1" in out + err
    assert "aws-access-token" in out + err
    assert key not in out + err  # --redact


@pytest.mark.docker
def test_clean_history_passes(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    repo = _repo_with_commit(tmp_path, "TIMEOUT_S = 30\n")
    assert gitleaks.main([], root=repo) == 0
    out, err = capfd.readouterr()
    assert "no leaks found" in out + err
