"""Shared fixtures for the API tests.

``repo_root`` is this checkout: tests that read committed files (STATUS.md, golden v1,
configs) read the real ones. Tests that need a dataset build a small one in a temp
repository (see ``sandbox_repo``), never the developer's ``out/``.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ledgerproof.api.app import create_app
from ledgerproof.api.settings import ApiSettings

REPO_ROOT = Path(__file__).resolve().parents[3]
COMMITTED = ("docs/STATUS.md", "evals/golden/v1", "config")

# The shape of the real interrupted local run (out/gates/L00-gate.log, 2026-12-19).
INTERRUPTED_LOG = """
=== gate-L00 [0/7] images
=== images: PASS (1.406 s) {'images': 11}

=== gate-L00 [1/7] stack
$ uv run --frozen python -m tools.stack up --timeout 180
=== stack: PASS (7.344 s) {'healthy_s': '6.8'}

=== gate-L00 [2/7] check
===================== 8 passed, 2636 deselected in 9.71s ======================
=== check: PASS (1004.250 s) {}

=== gate-L00 [3/7] generate
=== generate: PASS (47.578 s) {'elapsed_ms': 47578}

=== gate-L00 [4/7] verify
$ lp-verify --dataset out/chaos/seed-42-rows-100000
"""


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture
def client(repo_root: Path) -> TestClient:
    return TestClient(create_app(ApiSettings.for_repo(repo_root)))


@pytest.fixture
def sandbox_repo(tmp_path: Path) -> Path:
    """A temp repository with copies of the committed files the API reads and an empty out/."""
    root = tmp_path / "repo"
    for rel in COMMITTED:
        src = REPO_ROOT / rel
        if src.is_dir():
            shutil.copytree(src, root / rel)
        else:
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, root / rel)
    return root


@pytest.fixture
def client_for() -> Callable[[Path], TestClient]:
    def make(root: Path) -> TestClient:
        return TestClient(create_app(ApiSettings.for_repo(root)))

    return make


@pytest.fixture
def interrupted_log() -> str:
    return INTERRUPTED_LOG
