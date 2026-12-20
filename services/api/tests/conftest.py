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
    _copy_committed(root)
    return root


RUN_ID = "seed-4-rows-2500"


@pytest.fixture(scope="session")
def dataset_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A real lp-chaos dataset, generated once per session: 2,500 rows with evidence.

    The same small config as test_chaos_cli: small batches and an even currency mix, so
    2,500 rows hold every sub-type. Tests may import ledgerproof.testing; src may not.
    """
    import yaml  # noqa: PLC0415

    from ledgerproof.testing.chaos_generator.cli import main  # noqa: PLC0415
    from ledgerproof.testing.chaos_generator.config import (  # noqa: PLC0415
        load_generator_config,
    )

    data = load_generator_config(REPO_ROOT / "config/generator/default.v1.yaml").model_dump(
        mode="json"
    )
    data.update(
        min_per_subtype=2,
        batch_size_buckets=[[50, 90, 1]],
        currency_mix_bps={"INR": 2500, "USD": 2500, "EUR": 2500, "AED": 2500},
    )
    config = tmp_path_factory.mktemp("config") / "small.v1.yaml"
    config.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    out = tmp_path_factory.mktemp("dataset") / RUN_ID
    argv = ["generate", "--seed", "4", "--rows", "2500", "--config", str(config)]
    code = main([*argv, "--out", str(out), "--workers", "1", "--evidence", "all"])
    assert code == 0
    return out


def _copy_committed(root: Path) -> None:
    for rel in COMMITTED:
        src = REPO_ROOT / rel
        if src.is_dir():
            shutil.copytree(src, root / rel)
        else:
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, root / rel)


@pytest.fixture(scope="session")
def shared_repo(tmp_path_factory: pytest.TempPathFactory, dataset_template: Path) -> Path:
    """A read-only temp repository holding the session dataset. Tests must not modify it."""
    root = tmp_path_factory.mktemp("shared") / "repo"
    _copy_committed(root)
    shutil.copytree(dataset_template, root / "out" / "chaos" / RUN_ID)
    return root


@pytest.fixture
def dataset_repo(sandbox_repo: Path, dataset_template: Path) -> Path:
    """A per-test copy of the dataset that a test may tamper with."""
    shutil.copytree(dataset_template, sandbox_repo / "out" / "chaos" / RUN_ID)
    return sandbox_repo


@pytest.fixture(scope="session")
def shared_client(shared_repo: Path) -> TestClient:
    return TestClient(create_app(ApiSettings.for_repo(shared_repo)))


@pytest.fixture
def client_for() -> Callable[[Path], TestClient]:
    def make(root: Path) -> TestClient:
        return TestClient(create_app(ApiSettings.for_repo(root)))

    return make


@pytest.fixture
def interrupted_log() -> str:
    return INTERRUPTED_LOG
