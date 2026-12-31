"""Resumable capture and the completeness proof against the L01 stack (F3, F7; AT-6, AT-7).

The source is the simulated bank in ``sim_bank``, read by the PostgreSQL connector; landing
is the ``ledgerproof-l01-test`` bucket (1-day locks); metadata is ``ledgerproof_l01_test``.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

import psycopg
import pytest
from pydantic import SecretStr

from ledgerproof.core.clock import SystemClock
from ledgerproof.core.uuid7 import UUIDv7Generator
from ledgerproof.ingestion.capture import pipeline
from ledgerproof.ingestion.capture.chunks import CaptureSettings, frame_records
from ledgerproof.ingestion.capture.pipeline import Capture, RunSpec
from ledgerproof.ingestion.connector.base import ControlTotal, Cut, SourceConnector
from ledgerproof.ingestion.connector.client import HostClient
from ledgerproof.ingestion.connectors import postgresql
from ledgerproof.ingestion.contract.model import SourceContract, load_contract
from ledgerproof.ingestion.decode.client import ProcessRecordCore
from ledgerproof.ingestion.decode.protocol import RecordCore
from ledgerproof.ingestion.decode.reference import ReferenceRecordCore, commit_entries
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.proof.commit import BatchScope, batch_key, batch_salt_message
from ledgerproof.ingestion.proof.merkle import merkle_root
from ledgerproof.ingestion.states import Completeness, Independence, RunState
from ledgerproof.ingestion.store.capture_store import CaptureStore
from ledgerproof.ingestion.store.crypto import chunk_aad, open_chunk
from ledgerproof.ingestion.store.kms import DevKms
from ledgerproof.ingestion.store.metadata import RunKey
from ledgerproof.ingestion.store.migrate import migrate
from ledgerproof.ingestion.store.objects import ObjectStore, S3ObjectStore, Stored
from ledgerproof.ingestion.store.settings import (
    SIM_DATABASE,
    TEST_DATABASE,
    database_dsn,
    s3_access,
)
from ledgerproof.ingestion.types import LegalEntity, ObjectName, TenantId
from ledgerproof.testing.bank_simulator.generate import simulate
from ledgerproof.testing.bank_simulator.load_postgresql import load
from ledgerproof.testing.bank_simulator.model import Fault, PeriodStatus, SimLedger

pytestmark = pytest.mark.integration_l01

ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = ROOT / "infra" / "compose" / ".env"
BUCKET = "ledgerproof-l01-test"
CONTRACT = load_contract(
    ROOT / "config" / "sources" / "sim_gl.v1.yaml",
    ROOT / "config" / "schemas" / "source-contract.v1.schema.json",
)
LINES = CONTRACT.object
FACTORY = "ledgerproof.ingestion.connectors.postgresql:create"
FAKE_DECODER = Path(__file__).with_name("ing_fake_decoder.py")
# A close the simulator always has, whatever the size of the ledger: its first entry's.
ENTITY = LegalEntity("SIM-ENT-A")
SEED = 7
SMALL = CaptureSettings(version=1, max_records_per_chunk=7, decode_backoff_s=0)
CLOCK = SystemClock()
uuid7 = UUIDv7Generator(CLOCK).new


def env(name: str) -> str:
    pairs = (line.partition("=") for line in ENV_FILE.read_text(encoding="utf-8").splitlines())
    return {key.strip(): value.strip() for key, _, value in pairs}[name]


def sim_dsn(role: str) -> SecretStr:
    return database_dsn(role=role, database=SIM_DATABASE, env_file=ENV_FILE)


def meta_dsn(role: str) -> SecretStr:
    return database_dsn(role=role, database=TEST_DATABASE, env_file=ENV_FILE)


@contextmanager
def session(dsn: SecretStr, tenant: str | None = None) -> Iterator[psycopg.Connection]:
    try:
        connection = psycopg.connect(dsn.get_secret_value(), connect_timeout=10, autocommit=True)
    except psycopg.Error as error:
        raise ConnectionError(f"cannot connect: {error.sqlstate}") from None
    with connection:
        connection.execute("SET statement_timeout = '30s'")
        if tenant is not None:
            connection.execute("SELECT set_config('ledgerproof.tenant_id', %s, false)", (tenant,))
        yield connection


def fill(faults: frozenset[Fault] = frozenset(), lines: int = 40) -> SimLedger:
    ledger = simulate(SEED, lines, faults)
    load(ledger, sim_dsn("sim_owner"))
    return ledger


def source_config(*contracts: SourceContract) -> postgresql.PostgresConfig:
    return postgresql.PostgresConfig.model_validate(
        {
            "dsn": sim_dsn("lpi_source_ro"),
            "objects": contracts or (CONTRACT,),
            "keeper_lifetime_s": 300,
        }
    )


@pytest.fixture(scope="module", autouse=True)
def schema() -> None:
    migrate(meta_dsn("ingest_owner"))


@pytest.fixture(scope="module")
def objects() -> S3ObjectStore:
    return S3ObjectStore(BUCKET, s3_access(ENV_FILE))


@pytest.fixture(scope="module")
def kms() -> DevKms:
    return DevKms(bytes.fromhex(env("LPI_DEV_KMS_SEED")), environment="local")


@pytest.fixture
def tenant() -> TenantId:
    return TenantId(f"t-{uuid7().hex}")


class Make(Protocol):
    def __call__(
        self,
        *,
        source: SourceConnector | None = None,
        core: RecordCore | None = None,
        settings: CaptureSettings = SMALL,
        contracts: tuple[SourceContract, ...] = (CONTRACT,),
        store: ObjectStore | None = None,
    ) -> Capture: ...


@pytest.fixture
def make(tenant: TenantId, objects: S3ObjectStore, kms: DevKms) -> Make:
    def build(
        *,
        source: SourceConnector | None = None,
        core: RecordCore | None = None,
        settings: CaptureSettings = SMALL,
        contracts: tuple[SourceContract, ...] = (CONTRACT,),
        store: ObjectStore | None = None,
    ) -> Capture:
        return Capture(
            store=CaptureStore(meta_dsn("ingest_app"), tenant),
            objects=objects if store is None else store,
            kms=kms,
            source_id="sim_gl",
            source=postgresql.PostgresConnector(source_config(*contracts))
            if source is None
            else source,
            core=ReferenceRecordCore() if core is None else core,
            contracts={c.object: c for c in contracts},
            settings=settings,
            clock=CLOCK,
        )

    return build


def soon() -> datetime:
    return CLOCK.now() + timedelta(minutes=10)


def new_run(
    capture: Capture,
    period: str = "2026-01",
    epoch: int = 1,
    *,
    entity: str = ENTITY,
    ledger: str = "SIM-GL",
    source_id: str = "sim_gl",
) -> RunKey:
    spec = RunSpec(
        run=RunKey(legal_entity=LegalEntity(entity), run_id=f"run-{uuid7().hex}"),
        source_id=source_id,
        ledger=ledger,
        period=period,
        close_epoch=epoch,
        valid_from=datetime(2026, 1, 31, 18, 30, tzinfo=UTC),
    )
    return pipeline.open_run(capture, spec)


def state(capture: Capture, run: RunKey) -> RunState:
    return capture.store.latest_state(run)[1]


def audit_rows(tenant: TenantId) -> list[tuple[str, bytes]]:
    with session(meta_dsn("ingest_app"), tenant) as app:
        rows = app.execute("SELECT kind, payload FROM audit.audit_hash_chain ORDER BY seq")
        return [(str(kind), bytes(payload)) for kind, payload in rows.fetchall()]


def landed_root(capture: Capture, run: RunKey, obj: str = LINES) -> tuple[int, bytes]:
    """The record count and root, rebuilt here from the landed bytes alone."""
    spec = capture.store.run_spec(run)
    cut = capture.store.cut(run)
    assert cut is not None
    (batch,) = [b for b in capture.store.batches(run) if b.object_name == obj]
    scope = BatchScope(
        capture.store.tenant,
        run.legal_entity,
        spec.source_id,
        spec.ledger,
        obj,
        spec.period,
        spec.close_epoch,
        cut.kind,
        cut.value,
    )
    assert batch_key(scope) == batch.batch_key
    dek = capture.kms.unwrap_key(batch.wrapped_dek)
    k_batch = capture.kms.mac(batch_salt_message(batch.batch_key))
    entries: list[bytes] = []
    for chunk in capture.store.landed(run, batch.batch_key):
        sealed = capture.objects.get(chunk.object_key, chunk.version_id)
        plain = open_chunk(sealed, dek, chunk_aad(chunk.object_key, batch.batch_key, chunk.seq))
        spans = [span for span, _ in frame_records(plain, CONTRACT)]
        entries += commit_entries(plain, spans, k_batch, len(entries), CONTRACT.fingerprint)
    return len(entries), merkle_root(entries)


# ---------------------------------------------------------------- the whole close


def test_a_clean_close_is_captured_and_proved_complete(make: Make, tenant: TenantId) -> None:
    fill()
    with HostClient(FACTORY, source_config().to_wire()) as host:
        capture = make(source=host, core=ProcessRecordCore())
        run = new_run(capture)
        assert pipeline.capture_run(capture, run, deadline=soon()) is Completeness.COMPLETE
    assert state(capture, run) is RunState.PROVED
    (batch,) = capture.store.batches(run)
    proof = capture.store.proof(run, batch.batch_key)
    assert proof is not None
    assert (proof.verdict, proof.grade) == (Completeness.COMPLETE, Independence.LEDGER_BALANCE)
    assert (proof.record_count, proof.merkle_root) == landed_root(capture, run)
    assert proof.record_count == 40
    assert len(capture.store.landed(run, batch.batch_key)) == 6  # 40 lines, 7 a chunk
    assert capture.store.chain_is_intact()
    kinds = [kind for kind, _ in audit_rows(tenant)]
    assert kinds == ["pin"] + ["chunk"] * 6 + ["batch-end"] + ["decode"] * 6 + ["proof"]
    # The audit chain holds identifiers, digests and verdicts: no figure or text of a record.
    text = b"".join(payload for _, payload in audit_rows(tenant))
    assert b"SIM-ACC" not in text
    assert b"description" not in text


def test_dropped_row_is_incomplete(make: Make) -> None:
    fill(frozenset({Fault.DROP_ROW}))
    capture = make()
    run = new_run(capture)
    assert pipeline.capture_run(capture, run, deadline=soon()) is Completeness.INCOMPLETE
    assert state(capture, run) is RunState.HELD
    (batch,) = capture.store.batches(run)
    proof = capture.store.proof(run, batch.batch_key)
    assert proof is not None
    assert proof.reason == "DIFFERENCE"
    verdict = json.loads(proof.verdict_json)
    named = {(d["legal_entity"], d["currency"]) for d in verdict["differences"]}
    assert named
    assert all(entity.startswith("SIM") for entity, _ in named)
    assert verdict["object"] == LINES
    assert proof.record_count == 39


def test_missing_totals_are_unprovable(make: Make) -> None:
    fill(frozenset({Fault.NO_TOTALS}))
    capture = make()
    run = new_run(capture)
    assert pipeline.capture_run(capture, run, deadline=soon()) is Completeness.UNPROVABLE
    assert state(capture, run) is RunState.HELD
    (batch,) = capture.store.batches(run)
    proof = capture.store.proof(run, batch.batch_key)
    assert proof is not None
    assert (proof.reason, proof.grade) == ("NO_SUMS", None)


def test_wide_rows_are_captured_in_smaller_chunks(make: Make) -> None:
    """The source stops a chunk at the setting's bytes; it used to stop at its own, larger
    figure, and the capture then refused every chunk of a table with wide rows for good."""
    fill()
    with session(sim_dsn("sim_owner")) as owner:
        owner.execute("UPDATE public.journal_lines SET description = repeat('x', 1800)")
    capture = make(settings=CaptureSettings(version=1, max_chunk_bytes=8192, decode_backoff_s=0))
    run = new_run(capture)
    assert pipeline.capture_run(capture, run, deadline=soon()) is Completeness.COMPLETE
    (batch,) = capture.store.batches(run)
    landed = capture.store.landed(run, batch.batch_key)
    assert sum(chunk.record_count for chunk in landed) == 40
    assert len(landed) > 1
    assert all(chunk.byte_count <= 8192 for chunk in landed)


def test_a_record_wider_than_a_chunk_is_refused_by_name(make: Make) -> None:
    fill(lines=10)
    capture = make(settings=CaptureSettings(version=1, max_chunk_bytes=64, decode_backoff_s=0))
    run = new_run(capture)
    cut = pipeline.pin(capture, run, deadline=soon())
    try:
        with pytest.raises(IngestError) as caught:
            pipeline.extract_next(capture, run, LINES, deadline=soon())
    finally:
        capture.source.release_cut(cut)
    assert caught.value.code is ReasonCode.SOURCE_CHUNK_OVERSIZE


class StatesAnUnsignableTotal(postgresql.PostgresConnector):
    """A figure no manifest can hold: found when it is read, not hours later at the seal."""

    change: dict[str, object]

    def control_totals(self, obj: ObjectName, cut: Cut) -> tuple[ControlTotal, ...]:
        first, *rest = super().control_totals(obj, cut)
        return (first.model_copy(update=self.change), *rest)


@pytest.mark.parametrize(
    "change", [{"currency": "inr"}, {"scale": 39}, {"ledger": "SIM\nGL"}, {"period": "x" * 257}]
)
def test_a_total_that_cannot_be_signed_is_refused_when_it_is_read(
    make: Make, change: dict[str, object]
) -> None:
    fill(lines=5)
    source = StatesAnUnsignableTotal(source_config())
    source.change = change
    capture = make(source=source)
    run = new_run(capture)
    cut = pipeline.pin(capture, run, deadline=soon())
    try:
        assert not pipeline.extract_next(capture, run, LINES, deadline=soon()).done
        with pytest.raises(IngestError) as caught:
            pipeline.extract_next(capture, run, LINES, deadline=soon())
    finally:
        source.release_cut(cut)
    assert caught.value.code.value == "TOTAL_NOT_SIGNABLE"
    assert caught.value.ids == {"object": LINES}
    (batch,) = capture.store.batches(run)
    assert capture.store.batch_end(run, batch.batch_key) is None


def empty_close(ledger: SimLedger) -> PeriodStatus:
    """The closed period with nothing in it: after every generated one."""
    return max(ledger.statuses, key=lambda status: status.period)


def test_empty_object_is_complete(make: Make) -> None:
    """The source states the period as closed, and has no line and no balance at all."""
    close = empty_close(fill(frozenset({Fault.EMPTY_PERIOD})))
    with session(sim_dsn("sim_owner")) as owner:
        owner.execute("DELETE FROM public.journal_lines")
        owner.execute("DELETE FROM public.period_balances")
    capture = make()
    run = new_run(capture, close.period, entity=close.legal_entity, ledger=close.ledger)
    assert pipeline.capture_run(capture, run, deadline=soon()) is Completeness.COMPLETE
    (batch,) = capture.store.batches(run)
    proof = capture.store.proof(run, batch.batch_key)
    assert proof is not None
    assert (proof.record_count, proof.merkle_root, proof.reason) == (
        0,
        hashlib.sha256(b"").digest(),
        "EMPTY",
    )


def test_duplicate_key_is_refused_upstream_and_nothing_lands(make: Make) -> None:
    fill(frozenset({Fault.DUPLICATE_KEY}))
    capture = make()
    run = new_run(capture)
    cut = pipeline.pin(capture, run, deadline=soon())
    try:
        with pytest.raises(IngestError) as caught:
            pipeline.extract_next(capture, run, LINES, deadline=soon())
    finally:
        capture.source.release_cut(cut)  # failing a run is the workflow's step (Task 11)
    assert caught.value.code is ReasonCode.KEY_NOT_UNIQUE
    (batch,) = capture.store.batches(run)
    assert capture.store.landed(run, batch.batch_key) == []


def test_a_rejected_record_holds_the_run(make: Make) -> None:
    fill()
    bad = CONTRACT.model_copy(update={"object": "t_capture_bad"})
    with session(sim_dsn("sim_owner")) as owner:
        owner.execute("DROP TABLE IF EXISTS public.t_capture_bad")
        owner.execute(
            "CREATE TABLE public.t_capture_bad AS"
            " SELECT entry_id, line_no, legal_entity, ledger, period, account, currency, side,"
            " amount::text AS amount, posting_date, description FROM public.journal_lines"
        )
        owner.execute(
            "UPDATE public.t_capture_bad SET amount = '1e5'"
            " WHERE (entry_id, line_no) = (SELECT entry_id, line_no FROM public.t_capture_bad"
            " ORDER BY entry_id, line_no LIMIT 1)"
        )
        owner.execute("GRANT SELECT ON public.t_capture_bad TO lpi_source_ro")
    try:
        capture = make(contracts=(bad,))
        run = new_run(capture)
        assert pipeline.capture_run(capture, run, deadline=soon()) is Completeness.INCOMPLETE
        (batch,) = capture.store.batches(run)
        proof = capture.store.proof(run, batch.batch_key)
        assert proof is not None
        assert (proof.reason, proof.rejected) == ("REJECTED", 1)
        (first, *_) = capture.store.decoded(run, batch.batch_key)
        assert json.loads(first.rejects) == [
            {"pos": 0, "code": "AMOUNT_UNREPRESENTABLE", "field": "amount"}
        ]
        assert b"1e5" not in first.rejects
    finally:
        with session(sim_dsn("sim_owner")) as owner:
            owner.execute("DROP TABLE public.t_capture_bad")


# ---------------------------------------------------------------- the close itself


@pytest.mark.parametrize(
    ("close", "stated"),
    [
        (("SIM-LE-1", "2026-01", 1), "UNKNOWN"),  # no such entity at the source
        (("SIM-ENT-A", "2026-11", 1), "UNKNOWN"),  # no such period
        (("SIM-ENT-A", "2026-03", 1), "OPEN"),  # not closed yet
        (("SIM-ENT-A", "2026-01", 2), "CLOSED"),  # closed, but at another epoch
    ],
)
def test_a_close_the_source_does_not_confirm_is_refused(
    make: Make, tenant: TenantId, close: tuple[str, str, int], stated: str
) -> None:
    """Otherwise the manifest would sign a close that does not exist."""
    entity, period, epoch = close
    fill()
    capture = make()
    run = new_run(capture, period, epoch, entity=entity)
    try:
        with pytest.raises(IngestError) as caught:
            pipeline.pin(capture, run, deadline=soon())
    finally:
        cut = capture.store.cut(run)
        if cut is not None:
            capture.source.release_cut(cut)
    assert caught.value.code.value == "CLOSE_NOT_CONFIRMED"
    assert caught.value.ids["status"] == stated
    assert state(capture, run) is RunState.DETECTED
    assert capture.store.batches(run) == []
    assert audit_rows(tenant) == []


def test_a_run_for_another_source_is_refused(make: Make) -> None:
    """The manifest signs ``source_id``: it must be the source this capture really reads."""
    capture = make()
    with pytest.raises(IngestError) as caught:
        new_run(capture, source_id="other_gl")
    assert caught.value.code is ReasonCode.SOURCE_REQUEST_INVALID


class ClosesAfterTheCut(postgresql.PostgresConnector):
    """The source changes a period's status right after the cut is taken."""

    then = "OPEN"

    def acquire_cut(self) -> Cut:
        cut = super().acquire_cut()
        with session(sim_dsn("sim_owner")) as owner:
            owner.execute(
                "UPDATE public.period_status SET status = %s, close_epoch = 1", (self.then,)
            )
        return cut


@pytest.mark.parametrize(
    ("period", "then", "confirmed"), [("2026-01", "OPEN", True), ("2026-03", "CLOSED", False)]
)
def test_the_close_is_read_at_the_cut(make: Make, period: str, then: str, confirmed: bool) -> None:
    fill()
    source = ClosesAfterTheCut(source_config())
    source.then = then
    capture = make(source=source)
    run = new_run(capture, period)
    try:
        if confirmed:
            pipeline.pin(capture, run, deadline=soon())
            assert state(capture, run) is RunState.PINNED
        else:
            with pytest.raises(IngestError) as caught:
                pipeline.pin(capture, run, deadline=soon())
            assert caught.value.code.value == "CLOSE_NOT_CONFIRMED"
    finally:
        cut = capture.store.cut(run)
        assert cut is not None
        capture.source.release_cut(cut)


def test_the_audit_chain_says_the_close_was_confirmed(make: Make, tenant: TenantId) -> None:
    fill(lines=10)
    capture = make()
    capture.source.release_cut(pipeline.pin(capture, new_run(capture), deadline=soon()))
    ((kind, payload),) = audit_rows(tenant)
    assert kind == "pin"
    assert json.loads(payload)["close"] == {
        "legal_entity": "SIM-ENT-A",
        "ledger": "SIM-GL",
        "period": "2026-01",
        "close_epoch": 1,
        "status": "CLOSED",
    }


# ---------------------------------------------------------------- cut, retries and crashes


def unreachable() -> postgresql.PostgresConnector:
    """The same source while its server is down."""
    config = source_config().model_copy(
        update={"dsn": SecretStr("host=127.0.0.1 port=1 user=lpi_source_ro dbname=sim_bank")}
    )
    return postgresql.PostgresConnector(config)


def test_the_run_lands_when_the_source_is_down_at_release(make: Make) -> None:
    """Every record is landed: a source that cannot be told so must not undo that."""
    fill(lines=10)
    capture = make()
    up = capture.source
    run = new_run(capture)
    cut = pipeline.pin(capture, run, deadline=soon())
    try:
        while not pipeline.extract_next(capture, run, LINES, deadline=soon()).done:
            pass
        capture.source = unreachable()
        assert pipeline.finish_extract(capture, run, deadline=soon())
        assert state(capture, run) is RunState.LANDED
    finally:
        up.release_cut(cut)


class CannotRecordTheCut(CaptureStore):
    """The metadata store goes away just as the run's cut is to be recorded."""

    refused: Cut | None = None

    def record_cut(self, run: RunKey, cut: Cut, *, valid_from: datetime) -> Cut:
        self.refused = cut
        raise IngestError(ReasonCode.METADATA_STORE_FAILED)


def test_a_cut_that_cannot_be_recorded_is_released(make: Make, tenant: TenantId) -> None:
    """Nobody could find it again, and an open cut holds back the source's vacuum."""
    fill(lines=10)
    capture = make()
    run = new_run(capture)
    store = CannotRecordTheCut(meta_dsn("ingest_app"), tenant)
    capture.store = store
    with pytest.raises(IngestError) as caught:
        pipeline.pin(capture, run, deadline=soon())
    assert caught.value.code is ReasonCode.METADATA_STORE_FAILED
    assert store.refused is not None
    with pytest.raises(IngestError) as gone:
        capture.source.read_chunk(ObjectName(LINES), store.refused, None, 1)
    assert gone.value.code is ReasonCode.CUT_LOST


def test_lost_cut_never_mixes_rows(make: Make) -> None:
    fill()
    capture = make()
    first = new_run(capture)
    cut = pipeline.pin(capture, first, deadline=soon())
    assert not pipeline.extract_next(capture, first, LINES, deadline=soon()).done
    capture.source.release_cut(cut)  # the keeper ends: the snapshot is gone
    with pytest.raises(IngestError) as caught:
        pipeline.extract_next(capture, first, LINES, deadline=soon())
    assert caught.value.code is ReasonCode.CUT_LOST
    assert state(capture, first) is RunState.ABANDONED
    with pytest.raises(IngestError) as again:
        pipeline.extract_next(capture, first, LINES, deadline=soon())
    assert again.value.code is ReasonCode.RUN_STATE_REFUSED

    second = new_run(capture)
    assert pipeline.capture_run(capture, second, deadline=soon()) is Completeness.COMPLETE
    (old,) = capture.store.batches(first)
    (new,) = capture.store.batches(second)
    assert old.batch_key != new.batch_key
    old_keys = {c.object_key for c in capture.store.landed(first, old.batch_key)}
    new_keys = {c.object_key for c in capture.store.landed(second, new.batch_key)}
    assert len(old_keys) == 1
    assert not old_keys & new_keys
    assert capture.store.proof(second, new.batch_key).record_count == 40  # type: ignore[union-attr]


def test_retry_appends_no_duplicate_audit_row(make: Make, tenant: TenantId) -> None:
    fill()
    capture = make()
    run = new_run(capture)
    assert pipeline.capture_run(capture, run, deadline=soon()) is Completeness.COMPLETE
    before = audit_rows(tenant)
    cut = capture.store.cut(run)
    (batch,) = capture.store.batches(run)
    # Every step again, as a retried activity would run it: nothing new is written.
    assert pipeline.pin(capture, run, deadline=soon()) == cut
    assert pipeline.extract_next(capture, run, LINES, deadline=soon()).done
    assert pipeline.finish_extract(capture, run, deadline=soon())
    first = capture.store.decoded(run, batch.batch_key)[0]
    assert pipeline.decode_chunk(capture, run, LINES, 0, deadline=soon()) == first
    assert pipeline.mark_decoded(capture, run, deadline=soon())
    assert pipeline.prove(capture, run, deadline=soon()) is Completeness.COMPLETE
    assert pipeline.open_run(capture, capture.store.run_spec(run)) == run
    assert audit_rows(tenant) == before
    assert state(capture, run) is RunState.PROVED


class CrashAfterPut:
    """The real store, but the process "dies" right after the first put succeeds."""

    def __init__(self, store: ObjectStore) -> None:
        self.store = store
        self.crashed = False

    def put_once(self, key: str, data: bytes, retain_until: datetime) -> Stored:
        stored = self.store.put_once(key, data, retain_until)
        if not self.crashed:
            self.crashed = True
            raise SystemExit("killed after the put")
        return stored

    def get(self, key: str, version_id: str) -> bytes:
        return self.store.get(key, version_id)


def test_a_crash_between_landing_and_recording_resumes_without_loss(
    make: Make, objects: S3ObjectStore
) -> None:
    fill()
    crashing = CrashAfterPut(objects)
    capture = make(store=crashing)
    run = new_run(capture)
    pipeline.pin(capture, run, deadline=soon())
    with pytest.raises(SystemExit):
        pipeline.extract_next(capture, run, LINES, deadline=soon())
    (batch,) = capture.store.batches(run)
    assert capture.store.landed(run, batch.batch_key) == []  # landed, never recorded
    assert pipeline.capture_run(capture, run, deadline=soon()) is Completeness.COMPLETE
    proof = capture.store.proof(run, batch.batch_key)
    assert proof is not None
    assert (proof.record_count, proof.merkle_root) == landed_root(capture, run)


def test_a_decoder_that_never_answers_quarantines_its_chunk(make: Make) -> None:
    fill(lines=10)
    stuck = ProcessRecordCore(argv=[sys.executable, "-I", str(FAKE_DECODER), "sleep"], timeout_s=1)
    settings = CaptureSettings(
        version=1, max_records_per_chunk=7, decode_attempts=2, decode_backoff_s=0
    )
    capture = make(core=stuck, settings=settings)
    run = new_run(capture)
    assert pipeline.capture_run(capture, run, deadline=soon()) is Completeness.INCOMPLETE
    (batch,) = capture.store.batches(run)
    decoded = capture.store.decoded(run, batch.batch_key)
    assert [(d.outcome, d.reason_code) for d in decoded] == [("QUARANTINED", "DECODER_TIMEOUT")] * 2
    proof = capture.store.proof(run, batch.batch_key)
    assert proof is not None
    assert (proof.reason, proof.quarantined) == ("QUARANTINED", 2)
    # The bytes are still committed: the root covers every record.
    assert (proof.record_count, proof.merkle_root) == landed_root(capture, run)
    assert capture.store.quarantine_count(run) == 2


def test_a_step_past_its_deadline_does_nothing(make: Make) -> None:
    capture = make()
    run = new_run(capture)
    with pytest.raises(IngestError) as caught:
        pipeline.pin(capture, run, deadline=CLOCK.now() - timedelta(seconds=1))
    assert caught.value.code is ReasonCode.STEP_DEADLINE
    assert state(capture, run) is RunState.DETECTED


def test_steps_out_of_order_are_refused(make: Make) -> None:
    fill(lines=10)
    capture = make()
    run = new_run(capture)
    for step in (
        lambda: pipeline.extract_next(capture, run, LINES, deadline=soon()),
        lambda: pipeline.decode_chunk(capture, run, LINES, 0, deadline=soon()),
        lambda: pipeline.prove(capture, run, deadline=soon()),
    ):
        with pytest.raises(IngestError) as caught:
            step()
        assert caught.value.code is ReasonCode.RUN_STATE_REFUSED
    cut = pipeline.pin(capture, run, deadline=soon())
    try:
        assert not pipeline.finish_extract(capture, run, deadline=soon())  # nothing extracted yet
        assert not pipeline.mark_decoded(capture, run, deadline=soon())
    finally:
        capture.source.release_cut(cut)


def land_everything(capture: Capture, run: RunKey) -> None:
    """Pin, land every chunk and end the batch: the run is ``LANDED``, nothing decoded."""
    pipeline.pin(capture, run, deadline=soon())
    while not pipeline.extract_next(capture, run, LINES, deadline=soon()).done:
        pass
    assert pipeline.finish_extract(capture, run, deadline=soon())


def test_an_unknown_object_or_a_chunk_that_never_landed_is_refused(make: Make) -> None:
    fill(lines=10)
    capture = make()
    run = new_run(capture)
    pipeline.pin(capture, run, deadline=soon())
    with pytest.raises(IngestError) as unknown:
        pipeline.extract_next(capture, run, "no_such_object", deadline=soon())
    assert unknown.value.code is ReasonCode.SOURCE_REQUEST_INVALID
    land_everything(capture, run)
    (batch,) = capture.store.batches(run)
    past_the_end = len(capture.store.landed(run, batch.batch_key))
    with pytest.raises(IngestError) as missing:
        pipeline.decode_chunk(capture, run, LINES, past_the_end, deadline=soon())
    assert missing.value.code is ReasonCode.CHUNK_POSITION_INVALID
    assert capture.store.decoded(run, batch.batch_key) == []


class CrashAfterTypedPut:
    """The real store; once armed, the process "dies" right after the next put succeeds."""

    def __init__(self, store: ObjectStore) -> None:
        self.store = store
        self.armed = False
        self.first: Stored | None = None

    def put_once(self, key: str, data: bytes, retain_until: datetime) -> Stored:
        stored = self.store.put_once(key, data, retain_until)
        if self.armed and self.first is None:
            self.first = stored
            raise SystemExit("killed after the typed put")
        return stored

    def get(self, key: str, version_id: str) -> bytes:
        return self.store.get(key, version_id)


def test_a_crash_after_the_typed_copy_is_stored_resumes_and_keeps_that_copy(
    make: Make, objects: S3ObjectStore
) -> None:
    fill(lines=10)
    crashing = CrashAfterTypedPut(objects)
    capture = make(store=crashing)
    run = new_run(capture)
    land_everything(capture, run)
    crashing.armed = True  # the next put is chunk 0's typed Parquet
    with pytest.raises(SystemExit):
        pipeline.decode_chunk(capture, run, LINES, 0, deadline=soon())
    (batch,) = capture.store.batches(run)
    assert capture.store.decoded(run, batch.batch_key) == []  # stored, never recorded
    assert pipeline.capture_run(capture, run, deadline=soon()) is Completeness.COMPLETE
    first = crashing.first
    assert first is not None
    decoded = capture.store.decoded(run, batch.batch_key)
    assert [d.outcome for d in decoded] == ["DECODED", "DECODED"]  # 10 lines, 7 a chunk
    assert decoded[0].typed_version == first.version_id  # the copy from before the crash
    proof = capture.store.proof(run, batch.batch_key)
    assert proof is not None
    assert (proof.record_count, proof.merkle_root) == landed_root(capture, run)
