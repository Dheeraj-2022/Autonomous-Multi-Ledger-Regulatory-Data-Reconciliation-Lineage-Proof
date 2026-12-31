"""gate-L01's drivers: each runs real L01 code against the stack and prints one summary line.

They load the simulated bank, run the durable ingest workflow on a worker in this process
against the local Temporal server, export what was sealed, and run ``lpi-verify`` as a
separate process on the export. Runs go to the L01 database and its ``ledgerproof-proofs``
bucket, each under a tenant of its own. Summaries carry counts, states, reason codes,
hashes and relative paths: never a record, a key or a secret. Only the L01 stack can run
them, so their bodies are excluded from coverage; gate-L01 runs every one.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Final, TextIO

from temporalio.client import Client
from temporalio.worker import Worker

from ledgerproof.core.clock import SystemClock
from ledgerproof.core.uuid7 import UUIDv7Generator
from ledgerproof.ingestion.activities import IngestActivities
from ledgerproof.ingestion.capture import seal as sealing
from ledgerproof.ingestion.capture.chunks import load_settings
from ledgerproof.ingestion.capture.pipeline import Capture
from ledgerproof.ingestion.connector import conformance as checks
from ledgerproof.ingestion.connectors import postgresql
from ledgerproof.ingestion.contract.model import SourceContract, load_contract
from ledgerproof.ingestion.decode.reference import ReferenceRecordCore
from ledgerproof.ingestion.errors import IngestError
from ledgerproof.ingestion.proof.manifest import Identity
from ledgerproof.ingestion.proof.signing import key_fingerprint
from ledgerproof.ingestion.store.capture_store import CaptureStore
from ledgerproof.ingestion.store.kms import DevKms
from ledgerproof.ingestion.store.metadata import RunKey
from ledgerproof.ingestion.store.objects import S3ObjectStore
from ledgerproof.ingestion.store.settings import (
    DATABASE,
    ENV_FILE,
    SIM_DATABASE,
    database_dsn,
    s3_access,
)
from ledgerproof.ingestion.types import LegalEntity, TenantId
from ledgerproof.testing.bank_simulator.generate import simulate
from ledgerproof.testing.bank_simulator.load_postgresql import load
from ledgerproof.testing.bank_simulator.model import Fault
from ledgerproof.workflows.ingest_run import IngestRunWorkflow, RunOutcome, RunRef
from tools.gates.l01 import (
    NEGATIVE_LINES,
    ROOT,
    SLICE_LINES,
    SLICE_SEED,
    WORK,
    copy_landing,
    flip_one_byte,
    write_summary,
)

__all__ = ["conformance", "fresh", "negative", "slice_run"]

BUCKET: Final = "ledgerproof-proofs"
SOURCE: Final = "sim_gl"
CONTRACT_FILE: Final = ROOT / "config" / "sources" / "sim_gl.v1.yaml"
CONTRACT_SCHEMA: Final = ROOT / "config" / "schemas" / "source-contract.v1.schema.json"
SETTINGS_FILE: Final = ROOT / "config" / "ingestion" / "capture.v1.yaml"
SETTINGS_SCHEMA: Final = ROOT / "config" / "schemas" / "capture-settings.v1.schema.json"
WORKER: Final = Identity(kind="workload", subject="lpi-gate-l01-worker")
CLOCK: Final = SystemClock()
_uuid7 = UUIDv7Generator(CLOCK).new


def _env(name: str) -> str:  # pragma: no cover
    """One value of the local .env; never printed."""
    text = (ROOT / ENV_FILE).read_text(encoding="utf-8")
    pairs = (line.partition("=") for line in text.splitlines())
    return {key.strip(): value.strip() for key, _, value in pairs}[name]


@dataclass(frozen=True)
class _Stack:
    contract: SourceContract
    kms: DevKms
    source: postgresql.PostgresConnector

    def capture(self, tenant: str) -> Capture:  # pragma: no cover
        return Capture(
            store=CaptureStore(
                database_dsn(role="ingest_app", database=DATABASE), TenantId(tenant)
            ),
            objects=S3ObjectStore(BUCKET, s3_access(ROOT / ENV_FILE)),
            kms=self.kms,
            source_id=SOURCE,
            source=self.source,
            core=ReferenceRecordCore(),
            contracts={self.contract.object: self.contract},
            settings=load_settings(SETTINGS_FILE, SETTINGS_SCHEMA),
            clock=CLOCK,
        )


def _stack() -> _Stack:  # pragma: no cover
    contract = load_contract(CONTRACT_FILE, CONTRACT_SCHEMA)
    config = postgresql.PostgresConfig.model_validate(
        {
            "dsn": database_dsn(
                role="lpi_source_ro", database=SIM_DATABASE, env_file=ROOT / ENV_FILE
            ),
            "objects": (contract,),
            "keeper_lifetime_s": 600,
        }
    )
    kms = DevKms(bytes.fromhex(_env("LPI_DEV_KMS_SEED")), environment="local")
    return _Stack(contract, kms, postgresql.PostgresConnector(config))


def _load(lines: int, faults: frozenset[Fault] = frozenset()) -> None:  # pragma: no cover
    sim_owner = database_dsn(role="sim_owner", database=SIM_DATABASE, env_file=ROOT / ENV_FILE)
    load(simulate(SLICE_SEED, lines, faults), sim_owner)


def run_ref(period: str = "2026-01", close_epoch: int = 1) -> RunRef:
    """A run of a new tenant. The defaults name the close the simulated bank did close."""
    return RunRef(
        tenant_id=f"t-gate-{_uuid7().hex}",
        legal_entity="SIM-ENT-A",
        run_id=f"run-{_uuid7().hex}",
        source_id=SOURCE,
        ledger="SIM-GL",
        period=period,
        close_epoch=close_epoch,
        valid_from="2026-01-31T18:30:00.000000Z",
    )


async def _execute(
    factory: Callable[[str], Capture], ref: RunRef
) -> RunOutcome:  # pragma: no cover
    port = os.environ.get("LP_TEMPORAL_PORT", "7233")
    client = await Client.connect(f"127.0.0.1:{port}", namespace="default")
    queue = f"lpi-gate-{_uuid7().hex}"
    activities = IngestActivities(factory, identity=WORKER)
    with ThreadPoolExecutor(max_workers=4) as pool:
        async with Worker(
            client,
            task_queue=queue,
            workflows=[IngestRunWorkflow],
            activities=activities.all,
            activity_executor=pool,
        ):
            return await client.execute_workflow(
                IngestRunWorkflow.run,
                ref,
                id=f"lpi-gate-{ref.run_id}",
                task_queue=queue,
                execution_timeout=timedelta(minutes=20),
            )


def _run(
    stack: _Stack, ref: RunRef
) -> tuple[RunRef, RunOutcome, dict[str, object]]:  # pragma: no cover
    outcome = asyncio.run(_execute(stack.capture, ref))
    capture = stack.capture(ref.tenant_id)
    run = RunKey(LegalEntity(ref.legal_entity), ref.run_id)
    records = 0
    for batch in capture.store.batches(run):
        proof = capture.store.proof(run, batch.batch_key)
        records += proof.record_count if proof is not None else 0
    found: dict[str, object] = {
        "state": outcome.state,
        "completeness": outcome.completeness,
        "manifest_sha256": outcome.manifest_sha256,
        "reason": outcome.reason,
        "records": records,
    }
    return ref, outcome, found


def _verify(*args: str) -> tuple[int, dict[str, object]]:  # pragma: no cover
    """``lpi-verify`` in a process of its own, from this environment's scripts."""
    name = "lpi-verify.exe" if os.name == "nt" else "lpi-verify"
    exe = Path(sys.executable).parent / name
    done = subprocess.run(
        [str(exe), *args], cwd=ROOT, capture_output=True, text=True, check=False, timeout=600
    )
    try:
        report = json.loads(done.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        report = {}
    return done.returncode, report if isinstance(report, dict) else {}


def fresh(directory: Path, *, root: Path = ROOT) -> Path:
    """An empty output directory under ``root/out/gates/l01``; nothing else is ever removed."""
    target = (root / directory).resolve()
    if not target.is_relative_to((root / WORK).resolve()):
        message = f"{directory.as_posix()} is outside {WORK.as_posix()}"
        raise ValueError(message)
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    return target


def conformance(stream: TextIO) -> int:  # pragma: no cover
    _load(SLICE_LINES)
    stack = _stack()
    try:
        report = checks.run(lambda: stack.source)
    except IngestError as error:
        write_summary(stream, {"conformance": "FAIL", "reason": error.code.value})
        return 1
    records = {str(name): count for name, count in report.records.items()}
    write_summary(stream, {"conformance": "PASS", "records": records})
    return 0


def slice_run(out: Path, stream: TextIO) -> int:  # pragma: no cover
    target = fresh(out)
    _load(SLICE_LINES)
    stack = _stack()
    ref, outcome, found = _run(stack, run_ref())
    if outcome.state != "SEALED":
        write_summary(stream, found)
        return 1
    capture = stack.capture(ref.tenant_id)
    run = RunKey(LegalEntity(ref.legal_entity), ref.run_id)
    deadline = CLOCK.now() + timedelta(minutes=5)
    snapshot = sealing.seal(capture, run, identity=WORKER, deadline=deadline)  # the sealed one
    manifest = sealing.export_landing(capture, snapshot, target / "landing")
    bundle = sealing.export_bundle(capture, snapshot, stack.contract.object, 0, target)
    trusted = key_fingerprint(stack.kms.public_key())
    batch_exit, batch = _verify(
        "batch", str(manifest), "--landing", str(target / "landing"),
        "--trust-key", trusted, "--allow-dev-key",
    )  # fmt: skip
    record_exit, record = _verify("record", str(bundle), "--trust-key", trusted, "--allow-dev-key")
    (batch_key,) = [b.batch_key for b in snapshot.manifest.batches]
    found |= {
        "batch_exit": batch_exit,
        "batch_verdict": batch.get("verdict"),
        "record_exit": record_exit,
        "record_verdict": record.get("verdict"),
    }
    relative = {
        "bundle": bundle.relative_to(ROOT).as_posix(),
        "landing": (target / "landing").relative_to(ROOT).as_posix(),
        "manifest": manifest.relative_to(ROOT).as_posix(),
        "trusted_key": trusted,
        "batch_key": batch_key,
    }
    (target / "summary.json").write_text(json.dumps(relative, indent=2) + "\n", "utf-8")
    write_summary(stream, found)
    return 0 if batch_exit == record_exit == 0 else 1


def negative(slice_dir: Path, out: Path, stream: TextIO) -> int:  # pragma: no cover
    target = fresh(out)
    earlier = json.loads((ROOT / slice_dir / "summary.json").read_text("utf-8"))
    stack = _stack()
    found: dict[str, object] = {}
    for case, fault in (("drop_row", Fault.DROP_ROW), ("no_totals", Fault.NO_TOTALS)):
        _load(NEGATIVE_LINES, frozenset({fault}))
        _, _, found[case] = _run(stack, run_ref())
    _load(NEGATIVE_LINES)
    unconfirmed = {
        "unknown_period": run_ref(period="1999-12"),
        "open_period": run_ref(period="2026-03"),
        "wrong_epoch": run_ref(close_epoch=2),
    }
    for case, ref in unconfirmed.items():
        _, _, found[case] = _run(stack, ref)
    landing = copy_landing(ROOT / earlier["landing"], target / "flipped")
    flip_one_byte(landing)
    code, report = _verify(
        "batch", str(ROOT / earlier["manifest"]), "--landing", str(landing),
        "--trust-key", earlier["trusted_key"], "--allow-dev-key",
    )  # fmt: skip
    batch = report.get("batch")
    named = isinstance(batch, dict) and batch.get("batch_key") == earlier["batch_key"]
    found["flipped_byte"] = {
        "exit": code,
        "verdict": report.get("verdict"),
        "reason": report.get("reason"),
        "batch_named": named,
    }
    write_summary(stream, found)
    return 0
