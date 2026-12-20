"""Golden set v1: coverage, live schema validation, and provisional-L00 verdict labels."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

DECIMAL = r"^-?[0-9]+(\.[0-9]+)?$"


def test_api_golden_summary_of_the_committed_set(client: TestClient) -> None:
    body = client.get("/api/v1/golden").json()
    data = body["data"]
    assert len(data["records"]) == 100
    assert data["validation"] == {
        "schema_title": data["validation"]["schema_title"],
        "schema_valid": True,
        "record_count": 100,
        "errors": [],
    }
    coverage = data["coverage"]
    assert coverage["subtypes_covered"] == 12
    assert coverage["subtypes_total"] == 12
    assert coverage["minimum_per_subtype"] == 6
    assert all(row["count"] >= 6 and row["meets_minimum"] for row in coverage["per_subtype"])
    assert sum(row["count"] for row in coverage["per_subtype"]) == 100
    assert data["verdict_counts"] == {"ALLOW": 100, "DENY": 0}
    assert {r["verdict_provenance"] for r in data["records"]} == {"provisional-L00"}
    assert all(check["matches_committed"] for check in data["config_checks"])
    assert data["source_run"]["run"]["dataset_sha256"].startswith("c1345ce5")
    meta = body["meta"]
    assert meta["data_class"] == "synthetic-sandbox"
    assert "not a Cedar decision" in meta["label_semantics"]
    assert {s["kind"] for s in meta["sources"]} == {"repository"}


def test_api_golden_detail(client: TestClient) -> None:
    body = client.get("/api/v1/golden/golden-v1-0001").json()
    record = body["data"]
    assert record["golden_id"] == "golden-v1-0001"
    assert record["verdict_provenance"] == "provisional-L00"
    assert record["expected_cedar_verdict"] in {"ALLOW", "DENY"}
    import re  # noqa: PLC0415

    basis = record["verdict_basis"]
    for key in ("action_amount", "action_amount_reporting", "write_auto_threshold"):
        assert isinstance(basis[key], str)
        assert re.match(DECIMAL, basis[key])
    assert "not a Cedar decision" in body["meta"]["label_semantics"]


def test_api_golden_ids(client: TestClient) -> None:
    assert client.get("/api/v1/golden/golden-v1-9999").json()["error"]["code"] == "not_found"
    bad = client.get("/api/v1/golden/..%2Fetc")
    assert bad.status_code in {400, 404}
    assert client.get("/api/v1/golden/golden-v2-0001").status_code == 400


def _rewrite_first(root: Path, change: Callable[[dict[str, object]], object]) -> None:
    path = root / "evals/golden/v1/golden.jsonl"
    lines = path.read_text("utf-8").splitlines()
    first = json.loads(lines[0])
    change(first)
    lines[0] = json.dumps(first)
    path.write_text("\n".join(lines) + "\n", "utf-8")


def test_api_golden_refuses_non_provisional_verdict(
    sandbox_repo: Path, client_for: Callable[[Path], TestClient]
) -> None:
    _rewrite_first(sandbox_repo, lambda r: r.update(verdict_provenance="cedar-live"))
    res = client_for(sandbox_repo).get("/api/v1/golden")
    assert res.status_code == 500
    assert res.json()["error"]["code"] == "artifact_malformed"


def test_api_golden_refuses_schema_violation(
    sandbox_repo: Path, client_for: Callable[[Path], TestClient]
) -> None:
    _rewrite_first(sandbox_repo, lambda r: r.pop("root_cause"))
    res = client_for(sandbox_repo).get("/api/v1/golden")
    assert res.status_code == 500
    assert "root_cause" in (res.json()["error"]["detail"] or "")


def test_api_golden_refuses_category_not_matching_subtype(
    sandbox_repo: Path, client_for: Callable[[Path], TestClient]
) -> None:
    def swap(record: dict[str, object]) -> None:
        record["category"] = "FX_VARIANCE" if record["category"] != "FX_VARIANCE" else "MISSING_LEG"

    _rewrite_first(sandbox_repo, swap)
    res = client_for(sandbox_repo).get("/api/v1/golden")
    assert res.status_code == 500


@pytest.mark.parametrize("name", ["golden.jsonl", "source_run.json", "golden.schema.json"])
def test_api_golden_missing_file_is_unavailable(
    sandbox_repo: Path, client_for: Callable[[Path], TestClient], name: str
) -> None:
    (sandbox_repo / "evals/golden/v1" / name).unlink()
    res = client_for(sandbox_repo).get("/api/v1/golden")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "artifact_unavailable"
