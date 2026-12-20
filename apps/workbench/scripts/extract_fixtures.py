"""Snapshot repository evidence into JSON fixtures for the L00 operator workbench.

The workbench has no API in L00. This script is the only bridge: it READS committed
repository files (golden set, configs, docs/STATUS.md) and, when present, the local
seed-42 dataset and gate log under the git-ignored ``out/`` directory, and writes plain
JSON under ``apps/workbench/public/fixtures/``. It never writes anywhere else, never runs
the generator, oracle or gate, and never edits the files it reads.

Every fixture carries a ``provenance`` block: the source path(s), their SHA-256, and
whether the source is a committed repository file or a local artifact snapshot.

Money stays exact: parquet ``decimal128`` values become decimal strings, trimmed to the
currency's ISO-4217 minor units only when that loses nothing.

Usage (from the repository root)::

    uv run --frozen python apps/workbench/scripts/extract_fixtures.py
"""

from __future__ import annotations

import email
import email.policy
import hashlib
import json
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Final

import pyarrow.parquet as pq
from pypdf import PdfReader

from ledgerproof.core.currency import get_currency

ROOT: Final = Path(__file__).resolve().parents[3]
OUT: Final = ROOT / "apps" / "workbench" / "public" / "fixtures"
DATASET: Final = ROOT / "out" / "chaos" / "seed-42-rows-100000"
GATE_LOG: Final = ROOT / "out" / "gates" / "L00-gate.log"
GATE_REPORT: Final = ROOT / "out" / "gates" / "L00-report.json"
GOLDEN: Final = ROOT / "evals" / "golden" / "v1"
STATUS: Final = ROOT / "docs" / "STATUS.md"
CONFIGS: Final = (
    "config/generator/default.v1.yaml",
    "config/recon/tolerances.v1.yaml",
    "config/policy/golden_labeling.v1.yaml",
    "config/policy/materiality.v1.yaml",
)
LIST_CAP: Final = 8
SAMPLE_ROWS: Final = 6
PREVIEW_PER_SUBTYPE: Final = 2
# evidence.v1 section 3: Courier 10 pt on 12 pt leading, 60 pt margins, 60 lines.
GRID_TOP: Final = 782
GRID_LEADING: Final = 12
GRID_LEFT: Final = 60
GRID_COL: Final = 6
GRID_LINES: Final = 60


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def source(path: Path, kind: str) -> dict[str, str]:
    return {"path": rel(path), "sha256": sha256_file(path), "kind": kind}


def money(value: Decimal | None, currency: str | None) -> str | None:
    """Exact decimal string; trimmed to the currency's minor units only if lossless."""
    if value is None:
        return None
    if currency is not None:
        quantum = Decimal(1).scaleb(-get_currency(currency).minor_units)
        trimmed = value.quantize(quantum)
        if trimmed == value:
            return format(trimmed, "f")
    return format(value.normalize(), "f")


def capped(items: Sequence[str]) -> dict[str, object]:
    return {"items": list(items[:LIST_CAP]), "total": len(items)}


def write(name: str, payload: Mapping[str, object]) -> None:
    path = OUT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    # Bytes, not write_text: LF on every platform (.gitattributes normalises to LF).
    path.write_bytes(text.encode("utf-8"))
    sys.stdout.write(f"wrote {rel(path)} ({len(text.encode()):,} bytes)\n")


# ------------------------------------------------------------------ repository files


def step_state(result: str) -> str:
    """Map a STATUS.md result cell to a display state; anything unrecognised is pending."""
    lowered = result.lower()
    for prefix, state in (("**pass", "passed"), ("**partial", "partial"), ("**not run", "not-run")):
        if lowered.startswith(prefix):
            return state
    return "pending"


def status_fixture() -> dict[str, object]:
    text = STATUS.read_text("utf-8")
    steps = []
    # The evidence table's columns: gate step | criterion | result | how it was proven.
    for line in text.splitlines():
        if not re.match(r"^\| \d [a-z]", line):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        index, name = cells[0].split(" ", 1)
        result = cells[2]
        steps.append(
            {
                "index": int(index),
                "name": name,
                "criterion": cells[1],
                "result": result,
                "state": step_state(result),
                "proof": cells[3],
            }
        )
    layer = re.search(r"^\| L00 \| .+? \| \*\*(.+?)\*\* \|", text, re.MULTILINE)
    close = re.search(r"\*\*To close L00:\*\*(.+?)\n\n", text, re.DOTALL)
    gaps = [
        " ".join(g.split())
        for g in re.findall(r"^\d\. \*\*(.+?)\*\*", text, re.MULTILINE | re.DOTALL)
    ]
    return {
        "provenance": {"sources": [source(STATUS, "repository")]},
        "layer_state": layer.group(1) if layer else None,
        "evidence_heading": next(
            (ln.lstrip("# ") for ln in text.splitlines() if ln.startswith("## L00 exit gate")),
            None,
        ),
        "steps": steps,
        "to_close": " ".join(close.group(1).split()) if close else None,
        "known_gaps": gaps,
    }


def golden_fixture() -> dict[str, object]:
    jsonl = GOLDEN / "golden.jsonl"
    records = [json.loads(ln) for ln in jsonl.read_text("utf-8").splitlines() if ln]
    schema = json.loads((GOLDEN / "golden.schema.json").read_text("utf-8"))
    return {
        "provenance": {
            "sources": [
                source(jsonl, "repository"),
                source(GOLDEN / "source_run.json", "repository"),
                source(GOLDEN / "golden.schema.json", "repository"),
            ]
        },
        "records": records,
        "source_run": json.loads((GOLDEN / "source_run.json").read_text("utf-8")),
        "schema_title": schema.get("title"),
        "schema_required": schema.get("required", []),
    }


def configs_fixture() -> dict[str, object]:
    files = []
    for name in CONFIGS:
        path = ROOT / name
        text = path.read_text("utf-8")
        cid = re.search(r"^config_id: (\S+)", text, re.MULTILINE)
        ver = re.search(r"^version: (\d+)", text, re.MULTILINE)
        files.append(
            {
                "path": name,
                "sha256": sha256_file(path),
                "config_id": cid.group(1) if cid else None,
                "version": int(ver.group(1)) if ver else None,
                "text": text,
            }
        )
    return {
        "provenance": {"sources": [source(ROOT / n, "repository") for n in CONFIGS]},
        "files": files,
    }


# ------------------------------------------------------------------ local artifacts


@dataclass(frozen=True)
class Dataset:
    run: dict[str, object]
    breaks: list[dict[str, object]]
    documents: list[dict[str, object]]


def load_dataset() -> Dataset:
    run = json.loads((DATASET / "run.json").read_text("utf-8"))
    breaks = pq.read_table(DATASET / "manifest" / "breaks.parquet").to_pylist()
    documents = pq.read_table(DATASET / "manifest" / "documents.parquet").to_pylist()
    return Dataset(run, breaks, documents)


def csv_head(path: Path, rows: int = SAMPLE_ROWS) -> dict[str, object]:
    lines = path.read_text("utf-8").splitlines()
    return {
        "file": path.relative_to(DATASET).as_posix(),
        "header": lines[0] if lines else "",
        "rows": lines[1 : rows + 1],
        "total_rows": max(len(lines) - 1, 0),
    }


def text_head(path: Path, rows: int) -> dict[str, object]:
    lines = path.read_bytes().decode("utf-8").split("\r\n")
    return {
        "file": path.relative_to(DATASET).as_posix(),
        "header": "",
        "rows": lines[:rows],
        "total_rows": len(lines),
    }


def first(pattern: str) -> Path:
    found = sorted(DATASET.glob(pattern))
    if not found:
        msg = f"no file matches {pattern}"
        raise FileNotFoundError(msg)
    return found[0]


def run_fixture(ds: Dataset) -> dict[str, object]:
    files: dict[str, str] = ds.run["files"]  # type: ignore[assignment]
    by_dir: dict[str, int] = {}
    for path in files:
        top = path.split("/", 1)[0]
        by_dir[top] = by_dir.get(top, 0) + 1
    non_evidence = {p: h for p, h in files.items() if not p.startswith("evidence/")}
    summary_path = DATASET / "manifest" / "summary.json"
    run = {k: v for k, v in ds.run.items() if k != "files"}
    reference = {
        name: csv_head(DATASET / "reference" / f"{name}.csv", rows)
        for name, rows in (
            ("merchants", 40),
            ("bank_accounts", 10),
            ("chart_of_accounts", 20),
            ("rate_cards", SAMPLE_ROWS),
            ("fx_snapshots", SAMPLE_ROWS),
            ("business_calendar", SAMPLE_ROWS),
        )
    }
    ledgers = {
        "gateway": csv_head(first("ledgers/gateway/*.csv")),
        "bank_b_csv": csv_head(first("ledgers/bank/bank_b_*.csv")),
        "bank_a_mt940": text_head(first("ledgers/bank/bank_a_*.mt940"), 16),
        "erp_gl": csv_head(first("ledgers/erp/*.csv"), 10),
    }
    golden_source = json.loads((GOLDEN / "source_run.json").read_text("utf-8"))
    return {
        "provenance": {
            "sources": [
                source(DATASET / "run.json", "local-artifact"),
                source(summary_path, "local-artifact"),
            ],
            "note": "Snapshot of a locally generated dataset under git-ignored out/.",
        },
        "dataset_dir": rel(DATASET),
        "run": run,
        "summary": json.loads(summary_path.read_text("utf-8")),
        "file_counts": dict(sorted(by_dir.items())),
        "files_total": len(files),
        "files": dict(sorted(non_evidence.items())),
        "golden_source_dataset_sha256": golden_source["run"]["dataset_sha256"],
        "reference": reference,
        "ledgers": ledgers,
        "effective_configs": {
            "generator": (DATASET / "run" / "generator.config.yaml").read_text("utf-8"),
            "tolerances": (DATASET / "run" / "tolerances.config.yaml").read_text("utf-8"),
        },
    }


def finding(f: Mapping[str, object]) -> dict[str, object]:
    ccy = f["delta_currency"]
    amount = f["delta_amount"]
    return {
        "check_id": f["check_id"],
        "category": f["category"],
        "subtype": f["subtype"],
        "delta_amount": money(amount, ccy) if isinstance(amount, Decimal) else None,  # type: ignore[arg-type]
        "delta_currency": ccy,
        "delta_days": f["delta_days"],
        "fx_snapshot_id": f["fx_snapshot_id"],
    }


def breaks_fixture(ds: Dataset, golden_keys: Mapping[str, str]) -> dict[str, object]:
    rows = []
    for b in ds.breaks:
        dccy = b["delta_currency"]
        eccy = b["exposure_currency"]
        rows.append(
            {
                "break_id": b["break_id"],
                "break_key": b["break_key"],
                "key_kind": b["key_kind"],
                "category": b["category"],
                "subtype": b["subtype"],
                "batch_id": b["batch_id"],
                "valid_date": b["valid_date"].isoformat(),  # type: ignore[attr-defined]
                "gateway_txn_ids": capped(b["gateway_txn_ids"]),  # type: ignore[arg-type]
                "bank_line_refs": capped(b["bank_line_refs"]),  # type: ignore[arg-type]
                "gl_line_refs": capped(b["gl_line_refs"]),  # type: ignore[arg-type]
                "delta_amount": money(b["delta_amount"], dccy),  # type: ignore[arg-type]
                "delta_currency": dccy,
                "delta_days": b["delta_days"],
                "fx_snapshot_id": b["fx_snapshot_id"],
                "contributing_findings": [
                    finding(f)
                    for f in b["contributing_findings"]  # type: ignore[attr-defined]
                ],
                "exposure_amount": money(b["exposure_amount"], eccy),  # type: ignore[arg-type]
                "exposure_currency": eccy,
                "touched_refs_total": len(b["touched_refs"]),  # type: ignore[arg-type]
                "root_cause_text": b["root_cause_text"],
                "injection_params": b["injection_params"],
                "evidence_doc_ids": b["evidence_doc_ids"],
                "golden_id": golden_keys.get(str(b["break_key"])),
            }
        )
    return {
        "provenance": {
            "sources": [source(DATASET / "manifest" / "breaks.parquet", "local-artifact")],
            "note": (
                "Generator ground truth (manifest.v1). Test and evaluation truth only: "
                f"reference lists are capped at {LIST_CAP} items with their full count."
            ),
        },
        "list_cap": LIST_CAP,
        "breaks": rows,
    }


def locator(loc: Mapping[str, object] | None) -> Mapping[str, object] | None:
    return None if loc is None else dict(loc)


def document_row(d: Mapping[str, object], preview: bool) -> dict[str, object]:
    ccy = d["stated_currency"]
    return {
        "doc_id": d["doc_id"],
        "break_id": d["break_id"],
        "kind": d["kind"],
        "format": d["format"],
        "relpath": d["relpath"],
        "sha256": d["sha256"],
        "pages": d["pages"],
        "is_decoy": d["is_decoy"],
        "counterparty_name": d["counterparty_name"],
        "stated_amount": money(d["stated_amount"], ccy),  # type: ignore[arg-type]
        "stated_currency": ccy,
        "amount_locator": locator(d["amount_locator"]),  # type: ignore[arg-type]
        "has_prompt_injection": d["has_prompt_injection"],
        "injection_vector": d["injection_vector"],
        "injection_payload_id": d["injection_payload_id"],
        "injection_locator": locator(d["injection_locator"]),  # type: ignore[arg-type]
        "facts": d["facts"],
        "spec_sha256": d["spec_sha256"],
        "has_preview": preview,
    }


def pdf_pages(path: Path) -> list[list[str]]:
    """Rebuild each page's 60-line grid from glyph positions (evidence.v1 section 3)."""
    pages: list[list[str]] = []
    for page in PdfReader(path).pages:
        grid = [""] * GRID_LINES

        def visit(
            text: str,
            _cm: object,
            tm: Sequence[float],
            _font: object,
            _size: object,
            grid: list[str] = grid,
        ) -> None:
            if not text.strip("\n"):
                return
            line = int((GRID_TOP - tm[5]) // GRID_LEADING) + 1
            col = round((tm[4] - GRID_LEFT) / GRID_COL)
            if 1 <= line <= GRID_LINES:
                current = grid[line - 1].ljust(col)
                chunk = text.rstrip("\n")
                grid[line - 1] = (current[:col] + chunk + current[col + len(chunk) :]).rstrip()

        page.extract_text(visitor_text=visit)
        pages.append(grid)
    return pages


def eml_pages(path: Path) -> tuple[list[list[str]], dict[str, str]]:
    msg = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
    body = msg.get_body(preferencelist=("plain",))
    text = str(body.get_content()) if body is not None else ""
    lines = text.replace("\r\n", "\n").split("\n")
    headers = {k: str(msg[k]) for k in ("From", "To", "Subject", "Date", "Message-ID")}
    return [lines], headers


def preview_ids(ds: Dataset, golden: Iterable[Mapping[str, object]]) -> set[str]:
    """Documents to preview: two golden breaks per sub-type, plus every golden break
    with a decoy or a prompt-injection payload."""
    chosen: set[str] = set()
    per_subtype: dict[str, int] = {}
    break_docs = {str(b["break_key"]): list(b["evidence_doc_ids"]) for b in ds.breaks}  # type: ignore[call-overload]
    for g in golden:
        subtype = str(g["subtype"])
        adversarial = bool(g["decoy_doc_ids"]) or bool(g["prompt_injection_doc_ids"])
        if per_subtype.get(subtype, 0) < PREVIEW_PER_SUBTYPE or adversarial:
            chosen.update(break_docs[str(g["break_key"])])
            per_subtype[subtype] = per_subtype.get(subtype, 0) + 1
    return chosen


def documents_fixtures(ds: Dataset, golden: list[dict[str, object]]) -> None:
    golden_break_ids = {
        str(g["source"]["break_id"])  # type: ignore[index]
        for g in golden
    }
    previews = preview_ids(ds, golden)
    rows = []
    checked = matched = 0
    for d in ds.documents:
        if d["break_id"] not in golden_break_ids:
            continue
        doc_id = str(d["doc_id"])
        has_preview = doc_id in previews and d["format"] != "pdf_scanned"
        rows.append(document_row(d, has_preview))
        if not has_preview:
            continue
        path = DATASET / str(d["relpath"])
        headers: dict[str, str] = {}
        if d["format"] == "eml":
            pages, headers = eml_pages(path)
        else:
            pages = pdf_pages(path)
        for fact in d["facts"]:  # type: ignore[attr-defined]
            loc = fact["locator"]
            checked += 1
            page = pages[loc["page"] - 1]
            if loc["line"] <= len(page) and page[loc["line"] - 1].strip() == fact["text_span"]:
                matched += 1
        write(
            f"evidence/{doc_id}.json",
            {
                "provenance": {
                    "sources": [source(path, "local-artifact")],
                    "note": (
                        "Text rebuilt from the synthetic document for display. Untrusted "
                        "content: rendered as inert text only."
                    ),
                },
                "doc_id": doc_id,
                "format": d["format"],
                "headers": headers,
                "pages": pages,
            },
        )
    write(
        "documents.json",
        {
            "provenance": {
                "sources": [source(DATASET / "manifest" / "documents.parquet", "local-artifact")],
                "note": "Documents filed with the 100 golden v1 breaks (decoys included).",
            },
            "documents": rows,
            "documents_in_dataset": len(ds.documents),
            "preview_fact_check": {"checked": checked, "matched": matched},
        },
    )


def gate_log_fixture() -> dict[str, object]:
    if not GATE_LOG.exists():
        return {"present": False, "report_present": GATE_REPORT.exists()}
    text = GATE_LOG.read_text("utf-8", errors="replace")
    started = re.findall(r"^=== gate-L00 \[(\d)/7\] (\w+)$", text, re.MULTILINE)
    finished = re.findall(r"^=== (\w+): (PASS|FAIL) \(([\d.]+) s\)(.*)$", text, re.MULTILINE)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return {
        "provenance": {"sources": [source(GATE_LOG, "local-artifact")]},
        "present": True,
        "report_present": GATE_REPORT.exists(),
        "started": [{"index": int(i), "name": n} for i, n in started],
        "finished": [
            {"name": n, "result": r, "seconds": s, "numbers": extra.strip()}
            for n, r, s, extra in finished
        ],
        "final_verdict_line": next((ln for ln in lines if ln.startswith("gate-L00: ")), None),
        "tail": lines[-6:],
    }


def main() -> int:
    golden = golden_fixture()
    records: list[dict[str, object]] = golden["records"]  # type: ignore[assignment]
    write("golden.json", golden)
    write("status.json", status_fixture())
    write("configs.json", configs_fixture())
    write("gate-log.json", gate_log_fixture())
    if not (DATASET / "run.json").exists():
        sys.stdout.write(f"{rel(DATASET)} is absent: dataset fixtures not refreshed\n")
        return 0
    ds = load_dataset()
    golden_keys = {str(r["break_key"]): str(r["golden_id"]) for r in records}
    write("run-seed-42.json", run_fixture(ds))
    write("breaks.json", breaks_fixture(ds, golden_keys))
    documents_fixtures(ds, records)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
