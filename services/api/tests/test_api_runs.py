"""Dataset runs: listing states, run.v1 detail, raw samples and on-demand file integrity."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

RUN = "seed-1-rows-2500"
Client = Callable[[Path], TestClient]


def test_api_runs_absent_chaos_root(sandbox_repo: Path, client_for: Client) -> None:
    data = client_for(sandbox_repo).get("/api/v1/runs").json()["data"]
    assert data["chaos_root_present"] is False
    assert data["runs"] == []
    assert data["create_command"] == "uv run lp-chaos generate --seed 42 --rows 100000 --force"


def test_api_runs_lists_the_generated_run(shared_client: TestClient) -> None:
    body = shared_client.get("/api/v1/runs").json()
    [run] = body["data"]["runs"]
    assert run["run_id"] == RUN
    assert run["state"] == "complete"
    assert run["identity"]["seed"] == 1
    assert run["identity"]["rows"] == 2500
    assert run["identity"]["evidence"] is True
    assert run["is_golden_source"] is False  # seed 1 is not golden v1's dataset
    assert body["meta"]["data_class"] == "synthetic-sandbox"
    assert body["meta"]["sources"][0]["kind"] == "local-artifact"


def test_api_runs_incomplete_and_malformed_states(dataset_repo: Path, client_for: Client) -> None:
    chaos = dataset_repo / "out" / "chaos"
    (chaos / "half-done").mkdir()
    (chaos / "broken").mkdir()
    (chaos / "broken" / "run.json").write_text('{"schema_version": "run.v0"}', "utf-8")
    (chaos / "Not_A_Valid_Id").mkdir()
    runs = {
        r["run_id"]: r for r in client_for(dataset_repo).get("/api/v1/runs").json()["data"]["runs"]
    }
    assert set(runs) == {RUN, "half-done", "broken"}
    assert runs["half-done"]["state"] == "incomplete"
    assert runs["half-done"]["identity"] is None
    assert "run.json" in runs["half-done"]["problem"]
    assert runs["broken"]["state"] == "malformed"
    assert runs["broken"]["identity"] is None


def test_api_run_detail(shared_client: TestClient, shared_repo: Path) -> None:
    body = shared_client.get(f"/api/v1/runs/{RUN}").json()
    data = body["data"]
    record = json.loads((shared_repo / "out/chaos" / RUN / "run.json").read_text("utf-8"))
    assert data["record"]["dataset_sha256"] == record["dataset_sha256"]
    assert data["files_total"] == len(record["files"])
    assert set(data["file_counts"]) == {"evidence", "ledgers", "manifest", "reference", "run"}
    assert data["summary"]["break_events"] >= 24
    assert data["summary"]["event_rate"].count(".") == 1
    roles = {c["role"]: c for c in data["effective_configs"]}
    assert roles["tolerances"]["matches_run_record"] is True
    assert roles["tolerances"]["same_as_committed"] is True
    assert roles["generator"]["matches_run_record"] is True
    assert roles["generator"]["same_as_committed"] is False  # the small test config
    assert data["verifier"] is None  # STATUS.md's verify proof names seed 42, not this run
    assert "does not run lp-verify" in data["verification_note"]


def test_api_run_detail_quotes_status_for_the_verified_directory(
    dataset_repo: Path, client_for: Client
) -> None:
    chaos = dataset_repo / "out" / "chaos"
    (chaos / RUN).rename(chaos / "seed-42-rows-100000")
    data = client_for(dataset_repo).get("/api/v1/runs/seed-42-rows-100000").json()["data"]
    quote = data["verifier"]
    assert quote["source"] == "docs/STATUS.md"
    assert quote["step"]["index"] == 4
    assert quote["step"]["state"] == "passed"
    assert "2026-12-18/19" in quote["evidence_context"]
    assert "not re-verified" in quote["note"]


@pytest.mark.parametrize(
    ("path", "status", "code"),
    [
        ("/api/v1/runs/unknown-run", 404, "not_found"),
        ("/api/v1/runs/Bad_Id", 400, "invalid_parameter"),
    ],
)
def test_api_run_ids(shared_client: TestClient, path: str, status: int, code: str) -> None:
    res = shared_client.get(path)
    assert res.status_code == status
    assert res.json()["error"]["code"] == code


def test_api_run_detail_of_incomplete_run(dataset_repo: Path, client_for: Client) -> None:
    (dataset_repo / "out/chaos" / RUN / "run.json").unlink()
    res = client_for(dataset_repo).get(f"/api/v1/runs/{RUN}")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "artifact_unavailable"


def test_api_run_detail_refuses_tampered_summary(dataset_repo: Path, client_for: Client) -> None:
    summary = dataset_repo / "out/chaos" / RUN / "manifest/summary.json"
    summary.write_bytes(summary.read_bytes().replace(b'"break_events":', b'"break_events": '))
    res = client_for(dataset_repo).get(f"/api/v1/runs/{RUN}")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "integrity_mismatch"


def test_api_run_samples(shared_client: TestClient) -> None:
    body = shared_client.get(f"/api/v1/runs/{RUN}/samples?lines=5").json()
    data = body["data"]
    assert data["untrusted"] is True
    assert set(data["ledgers"]) == {"gateway", "bank_a_mt940", "bank_b_csv", "erp_gl"}
    assert set(data["reference"]) == {
        "merchants",
        "bank_accounts",
        "chart_of_accounts",
        "rate_cards",
        "fx_snapshots",
        "business_calendar",
    }
    gateway = data["ledgers"]["gateway"]
    assert len(gateway["lines"]) == 5
    assert gateway["total_lines"] > 5
    assert gateway["files_in_family"] >= 1
    assert gateway["file"].startswith("ledgers/gateway/")


@pytest.mark.parametrize("lines", [0, 51, -1])
def test_api_run_samples_bounds(shared_client: TestClient, lines: int) -> None:
    res = shared_client.get(f"/api/v1/runs/{RUN}/samples?lines={lines}")
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "invalid_parameter"


def test_api_run_integrity_intact(shared_client: TestClient) -> None:
    data = shared_client.get(f"/api/v1/runs/{RUN}/integrity").json()["data"]
    assert data["intact"] is True
    assert data["files_matching"] == data["files_recorded"] == data["files_present"]
    assert (data["missing_total"], data["extra_total"], data["mismatched_total"]) == (0, 0, 0)
    assert [h["name"] for h in data["tree_hashes"]] == [
        "dataset_sha256",
        "evidence_sha256",
        "output_sha256",
    ]
    assert all(h["matches"] and h["computed"] == h["stored"] for h in data["tree_hashes"])
    assert "does not rerun lp-verify" in data["scope"]


def test_api_run_integrity_reports_tampering(dataset_repo: Path, client_for: Client) -> None:
    run = dataset_repo / "out/chaos" / RUN
    ledger = next(iter(sorted((run / "ledgers" / "gateway").iterdir())))
    original = ledger.read_bytes()
    ledger.write_bytes(original + b"\n")
    (run / "reference" / "merchants.csv").unlink()
    (run / "ledgers" / "planted.csv").write_text("x\n", "utf-8")
    data = client_for(dataset_repo).get(f"/api/v1/runs/{RUN}/integrity").json()["data"]
    assert data["intact"] is False
    [mismatch] = data["mismatched"]
    assert mismatch["path"] == ledger.relative_to(run).as_posix()
    assert mismatch["stored"] == hashlib.sha256(original).hexdigest()
    assert mismatch["computed"] == hashlib.sha256(original + b"\n").hexdigest()
    assert [m["path"] for m in data["missing"]] == ["reference/merchants.csv"]
    assert [e["path"] for e in data["extra"]] == ["ledgers/planted.csv"]
    by_name = {h["name"]: h for h in data["tree_hashes"]}
    assert by_name["dataset_sha256"]["matches"] is False
    assert by_name["evidence_sha256"]["matches"] is True
