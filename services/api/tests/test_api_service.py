"""Health, capability disclosure, error envelope, headers and the ADR-0006 as_of refusal."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ledgerproof.api.settings import ApiSettings


def test_api_health(client: TestClient) -> None:
    res = client.get("/api/v1/health")
    assert res.status_code == 200
    body = res.json()
    assert body["data"] == {
        "status": "ok",
        "service": "ledgerproof-api",
        "api_version": "v1",
        "layer": "L00",
    }
    assert body["meta"]["data_class"] == "service-disclosure"
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["x-content-type-options"] == "nosniff"


def test_api_capabilities_disclose_what_is_not_built(client: TestClient) -> None:
    data = client.get("/api/v1/capabilities").json()["data"]
    assert data["read_only"] is True
    unavailable = {c["id"] for c in data["unavailable"]}
    assert {
        "ingestion",
        "reconciliation",
        "policy",
        "approvals",
        "write_back",
        "audit_chain",
        "run_generation",
    } <= unavailable
    assert all(c["available"] is False for c in data["unavailable"])
    assert all(c["available"] is True for c in data["available"])


@pytest.mark.parametrize("param", ["as_of_valid", "as_of_system"])
def test_api_as_of_is_refused_not_ignored(client: TestClient, param: str) -> None:
    res = client.get(f"/api/v1/health?{param}=2026-12-20T00:00:00Z")
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "bitemporal_unavailable"


def test_api_unknown_route_uses_error_envelope(client: TestClient) -> None:
    res = client.get("/api/v1/nope")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_api_rejects_write_methods(client: TestClient, method: str) -> None:
    res = client.request(method.upper(), "/api/v1/health")
    assert res.status_code == 405
    assert res.json()["error"]["code"] == "method_not_allowed"


def test_api_settings_refuse_non_repo(tmp_path: object) -> None:
    from pathlib import Path  # noqa: PLC0415

    assert isinstance(tmp_path, Path)
    with pytest.raises(ValueError, match="not a Ledgerproof checkout"):
        ApiSettings.for_repo(tmp_path)
