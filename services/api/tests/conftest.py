"""Shared fixtures for the API tests.

``repo_root`` is this checkout: tests that read committed files (STATUS.md, golden v1,
configs) read the real ones. Tests that need a dataset build a small one in a temp
repository (see ``sandbox_repo``), never the developer's ``out/``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ledgerproof.api.app import create_app
from ledgerproof.api.settings import ApiSettings

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture
def client(repo_root: Path) -> TestClient:
    return TestClient(create_app(ApiSettings.for_repo(repo_root)))
