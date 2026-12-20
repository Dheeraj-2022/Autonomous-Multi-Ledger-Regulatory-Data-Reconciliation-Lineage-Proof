"""File integrity of a run, re-computed with the run.v1 recipe (I-5 hashing; strict coverage).

``tree_sha256 = sha256(canonical_bytes([[posix_relpath, sha256(file)], ...]))`` with the pairs
sorted by relpath (docs/contracts/run.v1.md). This proves the files on disk are the files the
run recorded. It does not rerun lp-verify and proves nothing about reconciliation.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from ledgerproof.api.models.runs import FileIssue, HashComparison, RunIntegrity, RunRecord
from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.core.hashing import sha256_file_hex, sha256_hex

RUN_JSON: Final = "run.json"
DATASET_DIRS: Final = frozenset({"ledgers", "reference", "manifest", "run"})
SCOPE: Final = (
    "File integrity only: every file is re-hashed and the run.v1 tree hashes are recomputed "
    "and compared with the values stored in run.json. This does not rerun lp-verify and "
    "proves nothing about reconciliation correctness."
)


@dataclass(frozen=True, slots=True)
class Scan:
    files: dict[str, str]
    links: tuple[str, ...]


def scan(root: Path) -> Scan:
    """sha256 of every regular file under ``root`` except run.json. Links are never followed."""
    files: dict[str, str] = {}
    links: list[str] = []
    pending = [root]
    while pending:
        directory = pending.pop()
        for entry in sorted(directory.iterdir()):
            rel = entry.relative_to(root).as_posix()
            if entry.is_symlink() or entry.is_junction():
                links.append(rel)
            elif entry.is_dir():
                pending.append(entry)
            elif rel != RUN_JSON:
                files[rel] = sha256_file_hex(entry)
    return Scan(files=dict(sorted(files.items())), links=tuple(sorted(links)))


def tree_sha256(files: Mapping[str, str], include: Callable[[str], bool]) -> str:
    pairs = [[rel, digest] for rel, digest in sorted(files.items()) if include(rel)]
    return sha256_hex(canonical_bytes(pairs))


def _top(rel: str) -> str:
    return rel.split("/", 1)[0]


def check(run_id: str, root: Path, record: RunRecord, cap: int) -> RunIntegrity:
    started = time.perf_counter_ns()
    found = scan(root)
    stored = record.files
    missing = [
        FileIssue(path=p, stored=h, computed=None)
        for p, h in stored.items()
        if p not in found.files
    ]
    extra = [
        FileIssue(path=p, stored=None, computed=h)
        for p, h in found.files.items()
        if p not in stored
    ]
    mismatched = [
        FileIssue(path=p, stored=stored[p], computed=h)
        for p, h in found.files.items()
        if p in stored and stored[p] != h
    ]
    computed = {
        "dataset_sha256": tree_sha256(found.files, lambda r: _top(r) in DATASET_DIRS),
        "evidence_sha256": tree_sha256(found.files, lambda r: _top(r) == "evidence"),
        "output_sha256": tree_sha256(found.files, lambda _r: True),
    }
    recorded = {
        "dataset_sha256": record.dataset_sha256,
        "evidence_sha256": record.evidence_sha256,
        "output_sha256": record.output_sha256,
    }
    hashes = tuple(
        HashComparison(
            name=name,
            stored=recorded[name],
            computed=computed[name],
            matches=recorded[name] == computed[name],
        )
        for name in ("dataset_sha256", "evidence_sha256", "output_sha256")
    )
    elapsed_ms = (time.perf_counter_ns() - started) // 1_000_000
    return RunIntegrity(
        run_id=run_id,
        scope=SCOPE,
        files_recorded=len(stored),
        files_present=len(found.files),
        files_matching=len(stored) - len(missing) - len(mismatched),
        missing_total=len(missing),
        extra_total=len(extra),
        mismatched_total=len(mismatched),
        links_total=len(found.links),
        missing=tuple(missing[:cap]),
        extra=tuple(extra[:cap]),
        mismatched=tuple(mismatched[:cap]),
        links=found.links[:cap],
        list_cap=cap,
        tree_hashes=hashes,
        intact=not (missing or extra or mismatched or found.links),
        elapsed_ms=elapsed_ms,
    )
