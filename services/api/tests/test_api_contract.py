"""The OpenAPI contract: committed snapshot, GET-only, no number-typed money, as_of refused
everywhere, provenance on every success body. The TS client is generated from the snapshot."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ledgerproof.api import cli
from ledgerproof.api.app import create_app
from ledgerproof.api.settings import ApiSettings

SNAPSHOT = Path("apps/workbench/src/api/openapi.json")
RUN = "seed-1-rows-2500"


def _live(repo_root: Path) -> str:
    return cli.openapi_text(create_app(ApiSettings.for_repo(repo_root)))


def test_api_openapi_snapshot_is_current(repo_root: Path) -> None:
    committed = (repo_root / SNAPSHOT).read_text("utf-8")
    assert committed == _live(repo_root), (
        "OpenAPI drifted: run `uv run --frozen lp-api openapi --out "
        f"{SNAPSHOT}` then `python -m tools.ts gen-api`"
    )


def test_api_openapi_cli_writes_the_same_text(repo_root: Path, tmp_path: Path) -> None:
    out = tmp_path / "openapi.json"
    assert cli.main(["openapi", "--repo-root", str(repo_root), "--out", str(out)]) == 0
    assert out.read_text("utf-8") == _live(repo_root)


def test_api_openapi_documents_the_real_error_envelope(repo_root: Path) -> None:
    doc = json.loads(_live(repo_root))
    assert "HTTPValidationError" not in doc["components"]["schemas"]
    for path, ops in doc["paths"].items():
        responses = ops["get"]["responses"]
        assert "422" not in responses, path
        for status in ("400", "404", "409", "500"):
            ref = responses[status]["content"]["application/json"]["schema"]["$ref"]
            assert ref.endswith("/ErrorResponse"), (path, status)


def test_api_openapi_only_get(repo_root: Path) -> None:
    doc = json.loads(_live(repo_root))
    for path, ops in doc["paths"].items():
        assert set(ops) == {"get"}, path


def _walk(node: object, path: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(node, dict):
        if node.get("type") == "number":
            found.append(path)
        for key, value in node.items():
            found += _walk(value, f"{path}/{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            found += _walk(value, f"{path}/{i}")
    return found


def test_api_openapi_has_no_binary_float_anywhere(repo_root: Path) -> None:
    """I-1: money and rates are decimal strings; nothing in the contract is a JSON number."""
    assert _walk(json.loads(_live(repo_root))) == []


def test_api_openapi_money_is_a_decimal_string(repo_root: Path) -> None:
    schemas = json.loads(_live(repo_root))["components"]["schemas"]
    amount = schemas["Money"]["properties"]["amount"]
    assert amount["type"] == "string"
    assert re.fullmatch(amount["pattern"], "-425565.22")
    assert not re.fullmatch(amount["pattern"], "1e3")


def _get_paths() -> list[str]:
    """Every GET path of the published contract, with example ids filled in."""
    root = Path(__file__).resolve().parents[3]
    doc = json.loads(_live(root))
    fills = {
        "{run_id}": RUN,
        "{break_id}": "gt-000001",
        "{doc_id}": "DOC-00000001",
        "{golden_id}": "golden-v1-0001",
    }
    out = []
    for path, ops in doc["paths"].items():
        assert "get" in ops, path
        for key, value in fills.items():
            path = path.replace(key, value)  # noqa: PLW2901
        out.append(path)
    return sorted(out)


GET_PATHS = _get_paths()


def test_api_contract_lists_every_route() -> None:
    assert len(GET_PATHS) == 15, GET_PATHS  # a silent empty set would skip the checks below


@pytest.mark.parametrize("path", GET_PATHS)
def test_api_as_of_refused_on_every_route(shared_client: TestClient, path: str) -> None:
    for param in ("as_of_valid", "as_of_system"):
        res = shared_client.get(f"{path}?{param}=2026-12-20T00:00:00Z")
        assert res.status_code == 400, path
        assert res.json()["error"]["code"] == "bitemporal_unavailable"


@pytest.mark.parametrize("path", GET_PATHS)
def test_api_every_success_is_labelled(shared_client: TestClient, path: str) -> None:
    res = shared_client.get(path)
    assert res.status_code == 200, (path, res.text[:300])
    meta = res.json()["meta"]
    assert meta["layer"] == "L00"
    assert meta["temporal_model"] == "immutable-artifact"
    assert meta["data_class"] in {"synthetic-sandbox", "repository-document", "service-disclosure"}
    if meta["data_class"] != "service-disclosure":
        assert meta["sources"], path


def test_api_cli_serve_binds_loopback_by_default(
    repo_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[tuple[str, int]] = []
    import uvicorn  # noqa: PLC0415

    monkeypatch.setattr(uvicorn, "run", lambda _app, host, port, **_kw: calls.append((host, port)))
    assert cli.main(["serve", "--repo-root", str(repo_root)]) == 0
    assert calls == [("127.0.0.1", 8700)]
    assert "WARNING" not in capsys.readouterr().err
    everywhere = "0.0.0.0"  # noqa: S104 (proving the non-loopback warning)
    assert (
        cli.main(["serve", "--repo-root", str(repo_root), "--host", everywhere, "--port", "9"]) == 0
    )
    assert calls[-1] == (everywhere, 9)
    assert "not loopback" in capsys.readouterr().err


def test_api_cli_refuses_non_repo(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["openapi", "--repo-root", str(tmp_path), "--out", str(tmp_path / "x")]) == 2
    assert "not a Ledgerproof checkout" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("host", "loopback"), [("localhost", True), ("::1", True), ("example", False)]
)
def test_api_cli_is_loopback(host: str, loopback: bool) -> None:
    assert cli.is_loopback(host) is loopback
