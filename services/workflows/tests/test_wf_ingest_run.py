"""The durable ingest run (Task 11), on the real Temporal server, stores and simulated source.

The workflow drives the same idempotent steps the capture tests prove one at a time. These
tests prove what only the workflow adds: its history replays, holds no source value, a step
run again after it succeeded changes nothing, and a worker that dies mid-extract still ends
with every record committed once.
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import json
import os
import re
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final

import psycopg
import pytest
from psycopg import sql
from pydantic import SecretStr
from temporalio import activity
from temporalio.client import Client, WorkflowHistory
from temporalio.testing import ActivityEnvironment
from temporalio.worker import Replayer, Worker

from ledgerproof.core.clock import SystemClock
from ledgerproof.core.uuid7 import UUIDv7Generator
from ledgerproof.ingestion.activities import NOT_OPENED, IngestActivities
from ledgerproof.ingestion.capture.chunks import CaptureSettings, frame_records
from ledgerproof.ingestion.capture.pipeline import Capture
from ledgerproof.ingestion.connector.base import CHUNK_BYTES, Cut, RawChunk
from ledgerproof.ingestion.connectors import postgresql
from ledgerproof.ingestion.connectors.postgresql_keeper import APPLICATION_NAME
from ledgerproof.ingestion.contract.model import load_contract
from ledgerproof.ingestion.decode.reference import ReferenceRecordCore
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.proof.commit import batch_salt_message
from ledgerproof.ingestion.proof.manifest import Identity
from ledgerproof.ingestion.proof.merkle import leaf_hash, tree_head
from ledgerproof.ingestion.store.capture_store import CaptureStore
from ledgerproof.ingestion.store.crypto import chunk_aad, open_chunk
from ledgerproof.ingestion.store.kms import DevKms
from ledgerproof.ingestion.store.metadata import RunKey
from ledgerproof.ingestion.store.migrate import migrate
from ledgerproof.ingestion.store.objects import S3ObjectStore, Stored
from ledgerproof.ingestion.store.settings import (
    SIM_DATABASE,
    TEST_DATABASE,
    database_dsn,
    s3_access,
)
from ledgerproof.ingestion.types import LegalEntity, ObjectName, TenantId
from ledgerproof.testing.bank_simulator.generate import simulate
from ledgerproof.testing.bank_simulator.load_postgresql import load
from ledgerproof.testing.bank_simulator.model import Fault, SimLedger
from ledgerproof.workflows import ingest_run as names
from ledgerproof.workflows.ingest_run import (
    ChunkRef,
    Extracted,
    IngestRunWorkflow,
    RunOutcome,
    RunRef,
)

pytestmark = pytest.mark.integration_l01

ROOT: Final = Path(__file__).resolve().parents[3]
ENV_FILE: Final = ROOT / "infra" / "compose" / ".env"
CONTRACT: Final = load_contract(
    ROOT / "config" / "sources" / "sim_gl.v1.yaml",
    ROOT / "config" / "schemas" / "source-contract.v1.schema.json",
)
SMALL: Final = CaptureSettings(version=1, max_records_per_chunk=7, decode_backoff_s=0)
LINES: Final = 20
CLOCK: Final = SystemClock()
uuid7 = UUIDv7Generator(CLOCK).new
WORKER: Final = Identity(kind="workload", subject="lpi-ingest-worker-test")
# What a history may hold: identifiers, state names, hashes and numbers. No spaces, no
# decimal points, nothing long enough to be a record.
_RUN_TABLES: Final = (
    "audit.audit_hash_chain",
    "ingest.run_event",
    "ingest.run_cut",
    "ingest.batch_capture",
    "ingest.chunk_capture",
    "ingest.batch_end",
    "ingest.chunk_decode",
    "ingest.batch_proof",
    "ingest.run_software",
    "ingest.snapshot",
    "ingest.snapshot_object",
    "ingest.batch_seal",
)
_SAFE_TEXT: Final = re.compile(r"[A-Za-z0-9_:/-]{0,128}(?:\.[A-Za-z0-9_-]{1,64})?")


def env(name: str) -> str:
    pairs = (line.partition("=") for line in ENV_FILE.read_text(encoding="utf-8").splitlines())
    return {key.strip(): value.strip() for key, _, value in pairs}[name]


def meta_dsn(role: str) -> SecretStr:
    return database_dsn(role=role, database=TEST_DATABASE, env_file=ENV_FILE)


def sim_dsn(role: str) -> SecretStr:
    return database_dsn(role=role, database=SIM_DATABASE, env_file=ENV_FILE)


@contextmanager
def session(tenant: str) -> Iterator[psycopg.Connection]:
    dsn = meta_dsn("ingest_app").get_secret_value()
    with psycopg.connect(dsn, connect_timeout=10, autocommit=True) as connection:
        connection.execute("SET statement_timeout = '30s'")
        connection.execute("SELECT set_config('ledgerproof.tenant_id', %s, false)", (tenant,))
        yield connection


@pytest.fixture(scope="module", autouse=True)
def schema() -> None:
    migrate(meta_dsn("ingest_owner"))


@pytest.fixture(scope="module")
def kms() -> DevKms:
    return DevKms(bytes.fromhex(env("LPI_DEV_KMS_SEED")), environment="local")


@pytest.fixture
def ledger() -> SimLedger:
    sim = simulate(7, LINES, frozenset())
    load(sim, sim_dsn("sim_owner"))
    return sim


def connector() -> postgresql.PostgresConnector:
    config = postgresql.PostgresConfig.model_validate(
        {"dsn": sim_dsn("lpi_source_ro"), "objects": (CONTRACT,), "keeper_lifetime_s": 300}
    )
    return postgresql.PostgresConnector(config)


def make_capture(
    kms: DevKms, tenant: str, source: postgresql.PostgresConnector | None = None
) -> Capture:
    """A capture for one step. A worker shares one connector: it owns the cut's keeper."""
    return Capture(
        store=CaptureStore(meta_dsn("ingest_app"), TenantId(tenant)),
        objects=S3ObjectStore("ledgerproof-l01-test", s3_access(ENV_FILE)),
        kms=kms,
        source_id="sim_gl",
        source=source or connector(),
        core=ReferenceRecordCore(),
        contracts={CONTRACT.object: CONTRACT},
        settings=SMALL,
        clock=CLOCK,
    )


def new_ref() -> RunRef:
    return RunRef(
        tenant_id=f"t-{uuid7().hex}",
        legal_entity="SIM-ENT-A",
        run_id=f"run-{uuid7().hex}",
        source_id="sim_gl",
        ledger="SIM-GL",
        period="2026-01",
        close_epoch=1,
        valid_from="2026-01-31T18:30:00.000000Z",
    )


async def _run(
    steps: Sequence[Callable[..., object]], ref: RunRef
) -> tuple[RunOutcome, WorkflowHistory]:
    client = await Client.connect(f"127.0.0.1:{env_port()}", namespace="default")
    queue = f"lpi-test-{uuid7().hex}"
    with ThreadPoolExecutor(max_workers=4) as pool:
        async with Worker(
            client,
            task_queue=queue,
            workflows=[IngestRunWorkflow],
            activities=list(steps),
            activity_executor=pool,
        ):
            handle = await client.start_workflow(
                IngestRunWorkflow.run,
                ref,
                id=f"lpi-{uuid7().hex}",
                task_queue=queue,
                execution_timeout=timedelta(minutes=10),
            )
            outcome = await handle.result()
            history = await handle.fetch_history()
    return outcome, history


def env_port() -> str:
    """The compose file publishes Temporal on ``LP_TEMPORAL_PORT``, 7233 by default."""
    return os.environ.get("LP_TEMPORAL_PORT", "7233")


def run_workflow(
    steps: Sequence[Callable[..., object]], ref: RunRef
) -> tuple[RunOutcome, WorkflowHistory]:
    return asyncio.run(_run(steps, ref))


def activities_for(
    kms: DevKms,
    wrap: Callable[[Capture], Capture] | None = None,
    source: postgresql.PostgresConnector | None = None,
) -> IngestActivities:
    shared = source or connector()

    def factory(tenant: str) -> Capture:
        capture = make_capture(kms, tenant, shared)
        return wrap(capture) if wrap else capture

    return IngestActivities(factory, identity=WORKER)


def payload_values(history: WorkflowHistory) -> list[object]:
    """Every value any event of the history carries, decoded from its payloads."""
    found: list[object] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            if "data" in node and "metadata" in node:
                found.append(json.loads(base64.b64decode(node["data"])))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(json.loads(history.to_json()))
    return found


def leaves(value: object) -> Iterator[object]:
    if isinstance(value, dict):
        for item in value.values():
            yield from leaves(item)
    elif isinstance(value, list):
        for item in value:
            yield from leaves(item)
    else:
        yield value


def failure_texts(history: WorkflowHistory) -> list[str]:
    texts: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            if "message" in node and isinstance(node["message"], str):
                texts.append(node["message"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(json.loads(history.to_json()))
    return texts


def row_counts(tenant: str) -> dict[str, int]:
    """Rows of every table a run writes, as the tenant sees them."""
    counts: dict[str, int] = {}
    with session(tenant) as connection:
        for table in _RUN_TABLES:
            query = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(*table.split(".")))
            row = connection.execute(query).fetchone()
            assert row is not None
            counts[table] = int(row[0])
    return counts


# ---------------------------------------------------------------- the tests


def test_workflow_replays_from_recorded_history(kms: DevKms, ledger: SimLedger) -> None:
    outcome, history = run_workflow(activities_for(kms).all, ref := new_ref())
    assert outcome == RunOutcome(ref.run_id, "SEALED", "COMPLETE", outcome.manifest_sha256)
    assert re.fullmatch(r"[0-9a-f]{64}", outcome.manifest_sha256)
    replayed = asyncio.run(Replayer(workflows=[IngestRunWorkflow]).replay_workflow(history))
    assert replayed.replay_failure is None


def test_history_contains_only_ids_and_hashes(kms: DevKms, ledger: SimLedger) -> None:
    _, history = run_workflow(activities_for(kms).all, new_ref())
    values = [leaf for value in payload_values(history) for leaf in leaves(value)]
    assert values, "the history carried no payloads at all"
    for leaf in values:
        assert (
            leaf is None
            or isinstance(leaf, bool | int)
            or (isinstance(leaf, str) and _SAFE_TEXT.fullmatch(leaf))
        ), f"unexpected value in history: {type(leaf).__name__}"
    text = history.to_json()
    for line in ledger.lines:
        assert line.description is None or line.description not in text
        assert str(line.amount.unscaled) not in {str(v) for v in values}
        assert line.account not in {str(v) for v in values}
    assert failure_texts(history) == []


def test_activity_retried_after_success_changes_nothing(kms: DevKms, ledger: SimLedger) -> None:
    activities = activities_for(kms)
    outcome, _ = run_workflow(activities.all, ref := new_ref())
    before = row_counts(ref.tenant_id)
    environment = ActivityEnvironment()
    capture = make_capture(kms, ref.tenant_id)
    run = RunKey(LegalEntity(ref.legal_entity), ref.run_id)
    chunks = environment.run(activities.landed_chunks, ref)

    environment.run(activities.open_run, ref)
    assert environment.run(activities.pin, ref) == [CONTRACT.object]
    extracted = environment.run(activities.extract_next, ref, CONTRACT.object)
    assert extracted.done
    assert extracted.records == LINES
    assert environment.run(activities.finish_extract, ref)
    assert [environment.run(activities.decode_chunk, ref, c) for c in chunks] == ["DECODED"] * 3
    assert environment.run(activities.mark_decoded, ref)
    assert environment.run(activities.prove, ref) == "COMPLETE"
    assert environment.run(activities.seal, ref) == outcome.manifest_sha256
    assert environment.run(activities.fail_run, ref) == "SEALED"

    assert row_counts(ref.tenant_id) == before
    assert capture.store.latest_state(run)[1].value == "SEALED"


class WorkerKilledError(RuntimeError):
    """The worker died: raised once, after a chunk reached the store but before it was kept."""


class DiesAfterLanding(S3ObjectStore):
    killed: list[str]

    def put_once(self, key: str, data: bytes, retain_until: datetime) -> Stored:
        stored = super().put_once(key, data, retain_until)
        if "/chunks/" in key and not key.endswith("/0000000000") and not self.killed:
            self.killed.append(key)
            raise WorkerKilledError
        return stored


def test_worker_killed_during_extract_gives_the_same_root(kms: DevKms, ledger: SimLedger) -> None:
    killed: list[str] = []

    def dying(capture: Capture) -> Capture:
        store = DiesAfterLanding("ledgerproof-l01-test", s3_access(ENV_FILE))
        store.killed = killed
        capture.objects = store
        return capture

    outcome, history = run_workflow(activities_for(kms, dying).all, ref := new_ref())
    assert outcome.state == "SEALED"
    assert killed, "the kill point was never reached"
    retried = [m for m in failure_texts(history) if "WorkerKilledError" in m]
    assert retried, "the extract step did not fail at the kill point"

    # Rebuild the root from the landed bytes alone and compare it with the sealed one.
    capture = make_capture(kms, ref.tenant_id)
    run = RunKey(LegalEntity(ref.legal_entity), ref.run_id)
    (batch,) = capture.store.batches(run)
    landed = capture.store.landed(run, batch.batch_key)
    assert [chunk.seq for chunk in landed] == list(range(len(landed)))
    dek = capture.data_key(batch)
    k_batch = kms.mac(batch_salt_message(batch.batch_key))
    rebuilt: list[bytes] = []
    for chunk in landed:
        sealed = capture.objects.get(chunk.object_key, chunk.version_id)
        plain = open_chunk(sealed, dek, chunk_aad(chunk.object_key, batch.batch_key, chunk.seq))
        spans = [span for span, _ in frame_records(plain, CONTRACT)]
        entries = capture.core.commit(plain, spans, k_batch, chunk.first_pos, CONTRACT.fingerprint)
        rebuilt.extend(leaf_hash(entry) for entry in entries)
    assert len(rebuilt) == LINES
    proof = capture.store.proof(run, batch.batch_key)
    assert proof is not None
    assert proof.record_count == LINES
    assert tree_head(rebuilt) == proof.merkle_root


def test_an_incomplete_run_is_held_not_sealed(kms: DevKms) -> None:
    load(simulate(7, LINES, frozenset({Fault.DROP_ROW})), sim_dsn("sim_owner"))
    outcome, _ = run_workflow(activities_for(kms).all, ref := new_ref())
    assert outcome == RunOutcome(ref.run_id, "HELD", "INCOMPLETE", "")
    capture = make_capture(kms, ref.tenant_id)
    run = RunKey(LegalEntity(ref.legal_entity), ref.run_id)
    assert capture.store.latest_state(run)[1].value == "HELD"
    assert capture.store.snapshot_of(run) is None


class LosesTheCut(postgresql.PostgresConnector):
    """The cut's keeper ends after the first chunk, as when a source restarts mid-run."""

    reads = 0

    def read_chunk(
        self,
        obj: ObjectName,
        cut: Cut,
        after: bytes | None,
        limit: int,
        *,
        max_bytes: int = CHUNK_BYTES,
    ) -> RawChunk:
        self.reads += 1
        if self.reads == 2:
            self.release_cut(cut)
        return super().read_chunk(obj, cut, after, limit, max_bytes=max_bytes)


def test_a_lost_cut_abandons_the_run(kms: DevKms, ledger: SimLedger) -> None:
    config = postgresql.PostgresConfig.model_validate(
        {"dsn": sim_dsn("lpi_source_ro"), "objects": (CONTRACT,), "keeper_lifetime_s": 300}
    )
    source = LosesTheCut(config)
    outcome, history = run_workflow(activities_for(kms, source=source).all, ref := new_ref())
    assert outcome == RunOutcome(ref.run_id, "ABANDONED", "", "", "CUT_LOST")
    assert source.reads == 2
    capture = make_capture(kms, ref.tenant_id)
    run = RunKey(LegalEntity(ref.legal_entity), ref.run_id)
    assert capture.store.latest_state(run)[1].value == "ABANDONED"
    assert all(_SAFE_TEXT.fullmatch(text.split(" ", 1)[0]) for text in failure_texts(history))


def test_a_run_that_cannot_open_fails_with_its_reason(kms: DevKms) -> None:
    ref = dataclasses.replace(new_ref(), run_id="run id; with spaces")
    outcome, _ = run_workflow(activities_for(kms).all, ref)
    assert outcome == RunOutcome(ref.run_id, NOT_OPENED, "", "", "IDENTIFIER_UNSAFE")


def keepers(cut: Cut | None = None) -> int:
    """Keeper sessions open on the simulated source, or only the one that holds ``cut``."""
    holder = "" if cut is None else postgresql.parse_cut(cut).holder
    dsn = sim_dsn("lpi_source_ro").get_secret_value()
    with psycopg.connect(dsn, connect_timeout=10, autocommit=True) as connection:
        row = connection.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE starts_with(application_name, %s)",
            (APPLICATION_NAME + holder,),
        ).fetchone()
    assert row is not None
    return int(row[0])


def test_a_failed_step_is_recorded_and_releases_the_cut(kms: DevKms, ledger: SimLedger) -> None:
    """After pin, the worker's contract changes: the batch no longer matches it. The step is
    not retried, the run is ``FAILED`` and the cut it pinned is released.
    """
    changed = CONTRACT.model_copy(update={"version": CONTRACT.version + 1})
    steps: list[None] = []

    def contract_changes_after_pin(capture: Capture) -> Capture:
        steps.append(None)
        if len(steps) > 2:
            capture.contracts = {CONTRACT.object: changed}
        return capture

    activities = activities_for(kms, contract_changes_after_pin)
    outcome, _ = run_workflow(activities.all, ref := new_ref())
    assert outcome == RunOutcome(ref.run_id, "FAILED", "", "", "CAPTURE_INCONSISTENT")
    capture = make_capture(kms, ref.tenant_id)
    run = RunKey(LegalEntity(ref.legal_entity), ref.run_id)
    assert capture.store.latest_state(run)[1].value == "FAILED"
    assert capture.store.cut(run) is not None
    assert keepers() == 0


def test_a_failed_run_is_recorded_while_its_source_is_down(kms: DevKms, ledger: SimLedger) -> None:
    """The source being down is the likeliest reason to fail: it cannot block recording it."""
    environment = ActivityEnvironment()
    up = connector()
    activities = activities_for(kms, source=up)
    environment.run(activities.open_run, ref := new_ref())
    environment.run(activities.pin, ref)
    capture = make_capture(kms, ref.tenant_id, up)
    run = RunKey(LegalEntity(ref.legal_entity), ref.run_id)
    cut = capture.store.cut(run)
    assert cut is not None
    down = postgresql.PostgresConnector(
        up.config.model_copy(update={"dsn": SecretStr("host=127.0.0.1 port=1 dbname=sim_bank")})
    )
    try:
        assert environment.run(activities_for(kms, source=down).fail_run, ref) == "FAILED"
        assert capture.store.latest_state(run)[1].value == "FAILED"
        assert keepers(cut) == 1
        # Run again once the source is back, it still releases what the first try could not.
        assert environment.run(activities.fail_run, ref) == "FAILED"
        assert keepers(cut) == 0
    finally:
        up.release_cut(cut)


class DownForAWhile(postgresql.PostgresConnector):
    """The source answers no read for longer than six attempts, then is back."""

    refusals = 0

    def read_chunk(
        self,
        obj: ObjectName,
        cut: Cut,
        after: bytes | None,
        limit: int,
        *,
        max_bytes: int = CHUNK_BYTES,
    ) -> RawChunk:
        if self.refusals < 6:
            self.refusals += 1
            raise IngestError(ReasonCode.SOURCE_FAILED)
        return super().read_chunk(obj, cut, after, limit, max_bytes=max_bytes)


def test_a_run_outlasts_a_source_outage(kms: DevKms, ledger: SimLedger) -> None:
    source = DownForAWhile(connector().config)
    outcome, _ = run_workflow(activities_for(kms, source=source).all, ref := new_ref())
    assert source.refusals == 6
    assert (outcome.run_id, outcome.state, outcome.reason) == (ref.run_id, "SEALED", "")


class Unfinished:
    """Stand-in steps that report work still open, to test the workflow's own branches.

    The workflow is the thing under test here; the real steps are tested above and in the
    capture tests.
    """

    def __init__(self, *, landed: bool, decoded: bool) -> None:
        self.landed = landed
        self.decoded = decoded
        self.failed: list[str] = []

    def all(self) -> list[Callable[..., object]]:
        @activity.defn(name=names.OPEN_RUN)
        def open_run(ref: RunRef) -> None:
            return None

        @activity.defn(name=names.PIN)
        def pin(ref: RunRef) -> list[str]:
            return [CONTRACT.object]

        @activity.defn(name=names.EXTRACT_NEXT)
        def extract_next(ref: RunRef, obj: str) -> Extracted:
            return Extracted(done=True, chunks=0, records=0)

        @activity.defn(name=names.FINISH_EXTRACT)
        def finish_extract(ref: RunRef) -> bool:
            return self.landed

        @activity.defn(name=names.LANDED_CHUNKS)
        def landed_chunks(ref: RunRef) -> list[ChunkRef]:
            return []

        @activity.defn(name=names.MARK_DECODED)
        def mark_decoded(ref: RunRef) -> bool:
            return self.decoded

        @activity.defn(name=names.FAIL_RUN)
        def fail_run(ref: RunRef) -> str:
            self.failed.append(ref.run_id)
            return "FAILED"

        return [open_run, pin, extract_next, finish_extract, landed_chunks, mark_decoded, fail_run]


@pytest.mark.parametrize(("landed", "decoded"), [(False, True), (True, False)])
def test_a_step_left_unfinished_fails_the_run(landed: bool, decoded: bool) -> None:
    steps = Unfinished(landed=landed, decoded=decoded)
    outcome, _ = run_workflow(steps.all(), ref := new_ref())
    assert outcome == RunOutcome(ref.run_id, "FAILED", "", "", "CAPTURE_INCONSISTENT")
    assert steps.failed == [ref.run_id]
