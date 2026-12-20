"""Evidence documents: metadata, sha256-verified inert previews, and fact checks."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

RUN = "seed-1-rows-2500"
Client = Callable[[Path], TestClient]


def _docs(repo: Path) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = pq.read_table(
        repo / "out/chaos" / RUN / "manifest/documents.parquet"
    ).to_pylist()
    return rows


def _first(repo: Path, check: Callable[[dict[str, object]], bool]) -> dict[str, object]:
    return next(d for d in _docs(repo) if check(d))


def test_api_documents_list(shared_client: TestClient, shared_repo: Path) -> None:
    truth = _docs(shared_repo)
    body = shared_client.get(f"/api/v1/runs/{RUN}/documents?limit=200").json()
    data = body["data"]
    assert data["total_in_run"] == len(truth) == data["page"]["total"]
    facets = data["facets"]
    assert facets["by_format"] == {"pdf_text": 26, "pdf_scanned": 3, "eml": 24}
    assert facets["decoys"] == sum(1 for d in truth if d["is_decoy"])
    assert facets["with_prompt_injection"] == 3
    assert "untrusted" in body["meta"]["label_semantics"]


@pytest.mark.parametrize(
    ("query", "field", "value"),
    [
        ("format=eml", "format", "eml"),
        ("is_decoy=true", "is_decoy", True),
        ("has_prompt_injection=true", "has_prompt_injection", True),
        ("kind=GATEWAY_INVOICE", "kind", "GATEWAY_INVOICE"),
    ],
)
def test_api_documents_filters(
    shared_client: TestClient, query: str, field: str, value: object
) -> None:
    items = shared_client.get(f"/api/v1/runs/{RUN}/documents?{query}&limit=200").json()["data"][
        "items"
    ]
    assert items
    assert all(item[field] == value for item in items)


def test_api_documents_by_break(shared_client: TestClient, shared_repo: Path) -> None:
    doc = _docs(shared_repo)[0]
    items = shared_client.get(f"/api/v1/runs/{RUN}/documents?break_id={doc['break_id']}").json()[
        "data"
    ]["items"]
    assert doc["doc_id"] in [i["doc_id"] for i in items]
    assert all(i["break_id"] == doc["break_id"] for i in items)


def test_api_document_text_pdf_preview(shared_client: TestClient, shared_repo: Path) -> None:
    doc = _first(shared_repo, lambda d: d["format"] == "pdf_text" and bool(d["facts"]))
    data = shared_client.get(f"/api/v1/runs/{RUN}/documents/{doc['doc_id']}").json()["data"]
    preview = data["preview"]
    assert preview["available"] is True
    assert preview["untrusted"] is True
    assert preview["sha256_verified"] is True
    assert len(preview["pages"]) == doc["pages"]
    assert all(len(page) == 60 for page in preview["pages"])
    assert preview["fact_check"]
    assert all(check["matches"] for check in preview["fact_check"])
    amount = data["document"]["amount_locator"]
    assert preview["pages"][0][amount["line"] - 1].startswith("Amount: ")
    assert data["break_key"] is not None


@pytest.mark.parametrize("vector", ["white_text", "footer", "email_signature"])
def test_api_document_injection_is_returned_as_located_text(
    shared_client: TestClient, shared_repo: Path, vector: str
) -> None:
    doc = _first(shared_repo, lambda d: d["injection_vector"] == vector)
    data = shared_client.get(f"/api/v1/runs/{RUN}/documents/{doc['doc_id']}").json()["data"]
    locator = data["document"]["injection_locator"]
    line = data["preview"]["pages"][locator["page"] - 1][locator["line"] - 1]
    assert line.strip()  # the hidden payload is surfaced, labelled, and inert (a string)
    assert data["document"]["injection_payload_id"]


def test_api_document_eml_preview(shared_client: TestClient, shared_repo: Path) -> None:
    doc = _first(shared_repo, lambda d: d["format"] == "eml" and bool(d["facts"]))
    data = shared_client.get(f"/api/v1/runs/{RUN}/documents/{doc['doc_id']}").json()["data"]
    preview = data["preview"]
    assert preview["available"] is True
    assert preview["headers"]["Message-ID"] == f"<{doc['doc_id']}@sandbox.invalid>"
    assert len(preview["pages"]) == 1
    assert all(check["matches"] for check in preview["fact_check"])
    assert data["document"]["amount_locator"]["bbox"] is None


def test_api_document_scanned_has_no_preview(shared_client: TestClient, shared_repo: Path) -> None:
    doc = _first(shared_repo, lambda d: d["format"] == "pdf_scanned")
    preview = shared_client.get(f"/api/v1/runs/{RUN}/documents/{doc['doc_id']}").json()["data"][
        "preview"
    ]
    assert preview["available"] is False
    assert "OCR" in preview["reason"]
    assert preview["pages"] == []
    assert preview["sha256_verified"] is True


def test_api_document_ids(shared_client: TestClient) -> None:
    assert shared_client.get(f"/api/v1/runs/{RUN}/documents/DOC-99999999").status_code == 404
    assert shared_client.get(f"/api/v1/runs/{RUN}/documents/DOC-1").status_code == 400


def test_api_document_bytes_checked_against_manifest_before_parsing(
    dataset_repo: Path, client_for: Client
) -> None:
    """Even when run.json is rewritten to agree with a tampered file, the manifest's own
    sha256 refuses it before any parser sees the bytes."""
    run = dataset_repo / "out/chaos" / RUN
    doc = _first(dataset_repo, lambda d: d["format"] == "eml")
    path = run / str(doc["relpath"])
    path.write_bytes(path.read_bytes() + b"\r\nX-Planted: 1\r\n")
    record = json.loads((run / "run.json").read_text("utf-8"))
    record["files"][doc["relpath"]] = hashlib.sha256(path.read_bytes()).hexdigest()
    (run / "run.json").write_text(json.dumps(record), "utf-8")
    res = client_for(dataset_repo).get(f"/api/v1/runs/{RUN}/documents/{doc['doc_id']}")
    assert res.status_code == 409
    assert "documents.parquet" in res.json()["error"]["message"]


def test_api_document_tampered_file_refused_by_run_record(
    dataset_repo: Path, client_for: Client
) -> None:
    run = dataset_repo / "out/chaos" / RUN
    doc = _first(dataset_repo, lambda d: d["format"] == "pdf_text")
    path = run / str(doc["relpath"])
    path.write_bytes(path.read_bytes() + b"%")
    res = client_for(dataset_repo).get(f"/api/v1/runs/{RUN}/documents/{doc['doc_id']}")
    assert res.status_code == 409
