"""Layout tests: the repository matches CLAUDE.md section 4 and the uv workspace is importable."""

from __future__ import annotations

import importlib
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

SECTION_4_DIRS = (
    "services/ingestion",
    "services/matcher",
    "services/investigator",
    "services/policy",
    "services/lineage",
    "services/api",
    "services/workflows",
    "apps/workbench",
    "libs/core",
    "libs/mcp_tools",
    "libs/testing",
    "infra/terraform",
    "infra/helm",
    "infra/compose",
    "evals/golden",
    "evals/redteam",
    "docs/adr",
    "docs/plans",
)

PYTHON_PACKAGES = (
    "ledgerproof.core",
    "ledgerproof.testing",
    "ledgerproof.mcp_tools",
    "ledgerproof.ingestion",
    "ledgerproof.matcher",
    "ledgerproof.investigator",
    "ledgerproof.policy",
    "ledgerproof.lineage",
    "ledgerproof.api",
    "ledgerproof.workflows",
)


@pytest.mark.parametrize("rel", SECTION_4_DIRS)
def test_section4_dirs_exist_with_readme(rel: str) -> None:
    assert (ROOT / rel / "README.md").is_file(), f"{rel}/README.md missing"


@pytest.mark.parametrize("name", PYTHON_PACKAGES)
def test_every_python_member_importable(name: str) -> None:
    module = importlib.import_module(name)
    assert module.__doc__, f"{name} needs a docstring stating its purpose"


def _member_pyprojects() -> list[Path]:
    return sorted([*ROOT.glob("libs/*/pyproject.toml"), *ROOT.glob("services/*/pyproject.toml")])


def test_workspace_members_match_section4() -> None:
    members = {p.parent.relative_to(ROOT).as_posix() for p in _member_pyprojects()}
    expected = {d for d in SECTION_4_DIRS if d.startswith(("libs/", "services/"))}
    assert members == expected


@pytest.mark.parametrize("pyproject", [ROOT / "pyproject.toml", *_member_pyprojects()])
def test_requires_python_is_312(pyproject: Path) -> None:
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    assert data["project"]["requires-python"] == ">=3.12,<3.13"


def test_no_root_namespace_init() -> None:
    offenders = list(ROOT.glob("*/*/src/ledgerproof/__init__.py"))
    assert offenders == [], "ledgerproof must stay a PEP 420 namespace package"


def test_single_python_lockfile() -> None:
    assert (ROOT / "uv.lock").is_file()
    nested = list(ROOT.glob("*/*/uv.lock"))
    assert nested == []
