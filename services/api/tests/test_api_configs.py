"""Committed business-rule configs with their identity and content hash."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

from fastapi.testclient import TestClient


def test_api_configs_lists_committed_configs(client: TestClient, repo_root: Path) -> None:
    body = client.get("/api/v1/configs").json()
    files = {f["path"]: f for f in body["data"]["files"]}
    assert set(files) == {
        "config/generator/default.v1.yaml",
        "config/recon/tolerances.v1.yaml",
        "config/policy/golden_labeling.v1.yaml",
        "config/policy/materiality.v1.yaml",
    }
    tol = files["config/recon/tolerances.v1.yaml"]
    assert tol["config_id"] == "recon.tolerances"
    assert tol["version"] == 1
    raw = (repo_root / "config/recon/tolerances.v1.yaml").read_bytes()
    assert tol["sha256"] == hashlib.sha256(raw).hexdigest()
    assert tol["text"] == raw.decode("utf-8")
    assert tol["schema_path"] == "config/schemas/tolerances.v1.schema.json"
    assert body["meta"]["data_class"] == "repository-document"
    assert len(body["meta"]["sources"]) == 4


def test_api_configs_missing_identity_is_malformed(
    sandbox_repo: Path, client_for: Callable[[Path], TestClient]
) -> None:
    (sandbox_repo / "config/recon/tolerances.v1.yaml").write_text("x: 1\n", "utf-8")
    res = client_for(sandbox_repo).get("/api/v1/configs")
    assert res.status_code == 500
    assert "tolerances" in res.json()["error"]["message"]


def test_api_configs_missing_file_is_unavailable(
    sandbox_repo: Path, client_for: Callable[[Path], TestClient]
) -> None:
    (sandbox_repo / "config/policy/materiality.v1.yaml").unlink()
    res = client_for(sandbox_repo).get("/api/v1/configs")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "artifact_unavailable"
