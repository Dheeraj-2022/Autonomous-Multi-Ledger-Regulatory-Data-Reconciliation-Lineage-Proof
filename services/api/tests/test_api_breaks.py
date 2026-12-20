"""Manifest breaks: generator ground truth, filtered and paged server-side, money exact."""

from __future__ import annotations

import re
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

RUN = "seed-4-rows-2500"
DECIMAL = re.compile(r"^-?[0-9]+(\.[0-9]+)?$")
Client = Callable[[Path], TestClient]


def _manifest(repo: Path) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = pq.read_table(
        repo / "out/chaos" / RUN / "manifest/breaks.parquet"
    ).to_pylist()
    return rows


def test_api_breaks_page_and_facets(shared_client: TestClient, shared_repo: Path) -> None:
    truth = _manifest(shared_repo)
    body = shared_client.get(f"/api/v1/runs/{RUN}/breaks?limit=10").json()
    data = body["data"]
    assert data["page"] == {"offset": 0, "limit": 10, "total": len(truth)}
    assert data["total_in_run"] == len(truth)
    assert [b["break_id"] for b in data["items"]] == [r["break_id"] for r in truth[:10]]
    assert sum(data["facets"]["by_category"].values()) == len(truth)
    assert len(data["facets"]["by_category"]) == 7
    assert len(data["facets"]["by_subtype"]) == 12
    assert all(n >= 2 for n in data["facets"]["by_subtype"].values())
    assert "test" in body["meta"]["label_semantics"]
    assert "not" in body["meta"]["label_semantics"]
    assert body["meta"]["sources"][-1]["path"].endswith("manifest/breaks.parquet")


def test_api_breaks_money_is_exact(shared_client: TestClient, shared_repo: Path) -> None:
    truth = {r["break_id"]: r for r in _manifest(shared_repo)}
    items = shared_client.get(f"/api/v1/runs/{RUN}/breaks?limit=200").json()["data"]["items"]
    for item in items:
        row = truth[item["break_id"]]
        exposure = item["exposure"]
        assert DECIMAL.match(exposure["amount"])
        assert Decimal(exposure["amount"]) == row["exposure_amount"]
        assert exposure["currency"] == row["exposure_currency"]
        if row["delta_amount"] is None:
            assert item["delta"] is None
        else:
            assert Decimal(item["delta"]["amount"]) == row["delta_amount"]


@pytest.mark.parametrize(
    ("query", "check"),
    [
        ("category=TIMING_DIFFERENCE", lambda b: b["category"] == "TIMING_DIFFERENCE"),
        ("subtype=gst_rounding", lambda b: b["subtype"] == "gst_rounding"),
        ("subtype=settlement_lag_T%2B2", lambda b: b["subtype"] == "settlement_lag_T+2"),
        ("key_kind=BATCH", lambda b: b["key_kind"] == "BATCH"),
        ("in_golden=false", lambda b: b["golden_id"] is None),
    ],
)
def test_api_breaks_filters(
    shared_client: TestClient, query: str, check: Callable[[dict[str, object]], bool]
) -> None:
    data = shared_client.get(f"/api/v1/runs/{RUN}/breaks?{query}&limit=200").json()["data"]
    assert data["items"]
    assert all(check(b) for b in data["items"])
    assert data["page"]["total"] == len(data["items"])


def test_api_breaks_search_matches_refs(shared_client: TestClient, shared_repo: Path) -> None:
    row = _manifest(shared_repo)[0]
    ref = row["bank_line_refs"][0]  # type: ignore[index]
    data = shared_client.get(f"/api/v1/runs/{RUN}/breaks?q={ref}").json()["data"]
    assert row["break_id"] in [b["break_id"] for b in data["items"]]


@pytest.mark.parametrize(
    "query",
    ["category=NOT_A_CATEGORY", "subtype=nope", "limit=0", "limit=201", "offset=-1", "key_kind=X"],
)
def test_api_breaks_bad_filters(shared_client: TestClient, query: str) -> None:
    res = shared_client.get(f"/api/v1/runs/{RUN}/breaks?{query}")
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "invalid_parameter"


def test_api_break_detail(shared_client: TestClient, shared_repo: Path) -> None:
    row = max(_manifest(shared_repo), key=lambda r: len(r["gateway_txn_ids"]))  # type: ignore[arg-type]
    data = shared_client.get(f"/api/v1/runs/{RUN}/breaks/{row['break_id']}").json()["data"]
    assert data["gateway_txn_ids"] == row["gateway_txn_ids"]  # full lists, never truncated
    assert data["bank_line_refs"] == row["bank_line_refs"]
    assert data["gl_line_refs"] == row["gl_line_refs"]
    assert data["root_cause_text"] == row["root_cause_text"]
    assert data["evidence_doc_ids"] == row["evidence_doc_ids"]
    assert len(data["contributing_findings"]) == len(row["contributing_findings"])  # type: ignore[arg-type]
    assert data["contributing_findings"][0]["category"] == row["category"]


def test_api_break_detail_ids(shared_client: TestClient) -> None:
    assert shared_client.get(f"/api/v1/runs/{RUN}/breaks/gt-999999").status_code == 404
    assert shared_client.get(f"/api/v1/runs/{RUN}/breaks/GT-1").status_code == 400


def test_api_breaks_refuse_tampered_manifest(dataset_repo: Path, client_for: Client) -> None:
    path = dataset_repo / "out/chaos" / RUN / "manifest/breaks.parquet"
    path.write_bytes(path.read_bytes() + b"\0")
    res = client_for(dataset_repo).get(f"/api/v1/runs/{RUN}/breaks")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "integrity_mismatch"


def test_api_breaks_link_golden_only_for_the_golden_dataset(
    dataset_repo: Path, client_for: Client
) -> None:
    """golden_id is set only when the run's dataset_sha256 is golden v1's source dataset."""
    import json  # noqa: PLC0415

    run_json = dataset_repo / "out/chaos" / RUN / "run.json"
    record = json.loads(run_json.read_text("utf-8"))
    source = dataset_repo / "evals/golden/v1/source_run.json"
    golden_source = json.loads(source.read_text("utf-8"))
    golden_source["run"]["dataset_sha256"] = record["dataset_sha256"]
    source.write_text(json.dumps(golden_source), "utf-8")
    # Point golden v1's first record at this run's first break (same key and id).
    first = _manifest(dataset_repo)[0]
    jsonl = dataset_repo / "evals/golden/v1/golden.jsonl"
    lines = jsonl.read_text("utf-8").splitlines()
    head = json.loads(lines[0])
    head["break_key"] = first["break_key"]
    head["source"] = {"dataset_sha256": record["dataset_sha256"], "break_id": first["break_id"]}
    lines[0] = json.dumps(head)
    jsonl.write_text("\n".join(lines) + "\n", "utf-8")
    client = client_for(dataset_repo)
    item = client.get(f"/api/v1/runs/{RUN}/breaks?limit=1").json()["data"]["items"][0]
    assert item["golden_id"] == head["golden_id"]
    assert client.get("/api/v1/runs").json()["data"]["runs"][0]["is_golden_source"] is True
