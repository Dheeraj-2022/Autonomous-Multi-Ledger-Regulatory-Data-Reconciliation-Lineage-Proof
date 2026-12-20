"""``run.json``: what a dataset is made of and how to make it again (docs/contracts/run.v1.md).

Amendment A3: it holds hashes, configs and the seed, and no label information. It also
holds no timestamp, host name or absolute path, so one ``(seed, rows, config)`` gives the
same bytes everywhere.
"""

from __future__ import annotations

from collections.abc import Mapping
from importlib.metadata import version
from pathlib import Path
from typing import Final

from ledgerproof.core.canonical import CanonicalValue, canonical_bytes
from ledgerproof.core.hashing import sha256_hex
from ledgerproof.testing.chaos_generator.config import ConfigRef, config_fingerprint

RUN_JSON: Final = "run.json"
SCHEMA_VERSION: Final = "run.v1"
PACKAGE: Final = "ledgerproof-testing"
#: The structured dataset: everything a reconciler or the golden builder reads, plus the
#: configs that made it. Evidence bytes depend on the PDF libraries; these do not (R7).
DATASET_DIRS: Final = ("ledgers/", "reference/", "manifest/", "run/")
EVIDENCE_DIR: Final = "evidence/"


def _tree(files: Mapping[str, str]) -> str:
    """``tree_sha256`` of the listed files (same recipe as ``treehash``)."""
    return sha256_hex(canonical_bytes([[relpath, files[relpath]] for relpath in sorted(files)]))


def _ref(config: ConfigRef) -> dict[str, CanonicalValue]:
    return {"id": config.id, "version": config.version, "sha256": config.sha256}


def run_record(
    *, seed: int, rows: int, evidence: bool, out: Path, files: Mapping[str, str]
) -> dict[str, CanonicalValue]:
    """The record of the dataset under ``out``; ``files`` maps every file but run.json."""
    if RUN_JSON in files:
        msg = "run.json cannot hash itself"
        raise ValueError(msg)
    run_dir = out / "run"
    return {
        "schema_version": SCHEMA_VERSION,
        "generator": {"package": PACKAGE, "version": version(PACKAGE)},
        "seed": seed,
        "rows": rows,
        "evidence": evidence,
        "configs": {
            "generator": _ref(config_fingerprint(run_dir / "generator.config.yaml")),
            "tolerances": _ref(config_fingerprint(run_dir / "tolerances.config.yaml")),
        },
        "files": dict(sorted(files.items())),
        "dataset_sha256": _tree({k: v for k, v in files.items() if k.startswith(DATASET_DIRS)}),
        "evidence_sha256": _tree({k: v for k, v in files.items() if k.startswith(EVIDENCE_DIR)}),
        "output_sha256": _tree(files),
    }


def write_run_json(record: Mapping[str, CanonicalValue], out: Path) -> None:
    (out / RUN_JSON).write_bytes(canonical_bytes(dict(record)) + b"\n")
