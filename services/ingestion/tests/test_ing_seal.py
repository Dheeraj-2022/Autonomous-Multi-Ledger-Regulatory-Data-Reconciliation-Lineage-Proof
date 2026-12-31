"""Sealing against the L01 stack, and ``lpi-verify`` on what a real seal wrote (Task 10).

AT-5 (a changed byte in the landing zone names its batch), AT-15 (the typed form rebuilt from
the original bytes is logically identical), and the per-source manifest chain.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import psycopg
import pytest
from psycopg import sql
from pydantic import SecretStr

from ledgerproof.core.clock import SystemClock
from ledgerproof.core.uuid7 import UUIDv7Generator
from ledgerproof.ingestion.capture import pipeline, seal
from ledgerproof.ingestion.capture.chunks import CaptureSettings, from_parquet
from ledgerproof.ingestion.capture.pipeline import Capture, RunSpec
from ledgerproof.ingestion.connectors import postgresql
from ledgerproof.ingestion.contract.model import load_contract
from ledgerproof.ingestion.decode.frames import split_records
from ledgerproof.ingestion.decode.reference import ReferenceRecordCore
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.proof import cli, signing
from ledgerproof.ingestion.proof.bundle import read_bundle, verify_record
from ledgerproof.ingestion.proof.manifest import (
    Identity,
    manifest_bytes,
    manifest_sha256,
    read_signed,
    signing_message,
)
from ledgerproof.ingestion.states import Completeness, RunState
from ledgerproof.ingestion.store.capture_store import AuditEvent, CaptureStore, SealRecord
from ledgerproof.ingestion.store.crypto import chunk_aad, open_chunk
from ledgerproof.ingestion.store.kms import DevKms
from ledgerproof.ingestion.store.metadata import RunKey
from ledgerproof.ingestion.store.migrate import migrate
from ledgerproof.ingestion.store.objects import S3ObjectStore
from ledgerproof.ingestion.store.settings import (
    SIM_DATABASE,
    TEST_DATABASE,
    database_dsn,
    s3_access,
)
from ledgerproof.ingestion.types import LegalEntity, TenantId
from ledgerproof.testing.bank_simulator.generate import simulate
from ledgerproof.testing.bank_simulator.load_postgresql import load
from ledgerproof.testing.bank_simulator.model import Fault

pytestmark = pytest.mark.integration_l01

ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = ROOT / "infra" / "compose" / ".env"
CONTRACT = load_contract(
    ROOT / "config" / "sources" / "sim_gl.v1.yaml",
    ROOT / "config" / "schemas" / "source-contract.v1.schema.json",
)
LINES = CONTRACT.object
ENTITY = LegalEntity("SIM-ENT-A")
SMALL = CaptureSettings(version=1, max_records_per_chunk=7, decode_backoff_s=0)
CLOCK = SystemClock()
uuid7 = UUIDv7Generator(CLOCK).new
WORKER = Identity(kind="workload", subject="lpi-ingest-worker-test")


def env(name: str) -> str:
    pairs = (line.partition("=") for line in ENV_FILE.read_text(encoding="utf-8").splitlines())
    return {key.strip(): value.strip() for key, _, value in pairs}[name]


def meta_dsn(role: str) -> SecretStr:
    return database_dsn(role=role, database=TEST_DATABASE, env_file=ENV_FILE)


def sim_dsn(role: str) -> SecretStr:
    return database_dsn(role=role, database=SIM_DATABASE, env_file=ENV_FILE)


@contextmanager
def session(dsn: SecretStr, tenant: str | None = None) -> Iterator[psycopg.Connection]:
    connection = psycopg.connect(dsn.get_secret_value(), connect_timeout=10, autocommit=True)
    with connection:
        connection.execute("SET statement_timeout = '30s'")
        if tenant is not None:
            connection.execute("SELECT set_config('ledgerproof.tenant_id', %s, false)", (tenant,))
        yield connection


@pytest.fixture(scope="module", autouse=True)
def schema() -> None:
    migrate(meta_dsn("ingest_owner"))


@pytest.fixture(scope="module")
def kms() -> DevKms:
    return DevKms(bytes.fromhex(env("LPI_DEV_KMS_SEED")), environment="local")


@pytest.fixture
def capture(kms: DevKms) -> Capture:
    tenant = TenantId(f"t-{uuid7().hex}")
    config = postgresql.PostgresConfig.model_validate(
        {"dsn": sim_dsn("lpi_source_ro"), "objects": (CONTRACT,), "keeper_lifetime_s": 300}
    )
    return Capture(
        store=CaptureStore(meta_dsn("ingest_app"), tenant),
        objects=S3ObjectStore("ledgerproof-l01-test", s3_access(ENV_FILE)),
        kms=kms,
        source_id="sim_gl",
        source=postgresql.PostgresConnector(config),
        core=ReferenceRecordCore(),
        contracts={LINES: CONTRACT},
        settings=SMALL,
        clock=CLOCK,
    )


def soon() -> datetime:
    return CLOCK.now() + timedelta(minutes=10)


def opened_run(capture: Capture) -> RunKey:
    spec = RunSpec(
        run=RunKey(legal_entity=ENTITY, run_id=f"run-{uuid7().hex}"),
        source_id="sim_gl",
        ledger="SIM-GL",
        period="2026-01",
        close_epoch=1,
        valid_from=datetime(2026, 1, 31, 18, 30, tzinfo=UTC),
    )
    return pipeline.open_run(capture, spec)


def proved_run(capture: Capture, faults: frozenset[Fault] = frozenset(), lines: int = 12) -> RunKey:
    load(simulate(7, lines, faults), sim_dsn("sim_owner"))
    run = opened_run(capture)
    pipeline.capture_run(capture, run, deadline=soon())
    return run


def trusted(kms: DevKms) -> str:
    return signing.key_fingerprint(kms.public_key())


def audit_kinds(capture: Capture) -> list[str]:
    with session(meta_dsn("ingest_app"), capture.store.tenant) as app:
        rows = app.execute("SELECT kind FROM audit.audit_hash_chain ORDER BY seq").fetchall()
    return [str(kind) for (kind,) in rows]


def run_cli(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, object]]:
    code = cli.main(list(argv))
    report: dict[str, object] = json.loads(capsys.readouterr().out)
    return code, report


# ---------------------------------------------------------------- sealing


def test_a_complete_run_seals_once_with_a_signed_manifest(capture: Capture, kms: DevKms) -> None:
    run = proved_run(capture)
    sealed = seal.seal(capture, run, identity=WORKER, deadline=soon())
    assert capture.store.latest_state(run)[1] is RunState.SEALED
    manifest = sealed.manifest
    assert (manifest.snapshot_version, manifest.supersedes, manifest.prev_manifest_sha256) == (
        1,
        None,
        None,
    )
    assert manifest.status == "COMPLETE"
    assert manifest.acting_identity == WORKER
    assert manifest.signing_key.key_class == "dev-key"
    assert manifest.software.connector == "postgresql/1"
    (batch,) = manifest.batches
    proof = capture.store.proof(run, bytes.fromhex(batch.batch_key))
    assert proof is not None
    assert (batch.record_count, batch.merkle_root) == (proof.record_count, proof.merkle_root.hex())
    assert batch.control_totals
    # The stored object is the signed manifest, under its own hash, and the signature holds.
    stored = read_signed(capture.objects.get(sealed.object_key, sealed.version_id))
    assert stored == sealed.signed
    assert sealed.object_key.endswith(manifest_sha256(manifest))
    assert signing.verify_signature(
        kms.public_key(), signing_message(manifest), bytes.fromhex(sealed.signed.signature)
    )
    assert audit_kinds(capture)[-1] == "seal"
    assert capture.store.chain_is_intact()
    # Sealing again returns the same snapshot and writes nothing.
    before = audit_kinds(capture)
    assert seal.seal(capture, run, identity=WORKER, deadline=soon()) == sealed
    assert audit_kinds(capture) == before


def test_names_that_are_not_ascii_seal_and_verify(
    capture: Capture, kms: DevKms, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Another entity in the table has an accent in its name: that cannot stop this close."""
    name = "Société Générale Zürich"
    load(simulate(7, 12, frozenset()), sim_dsn("sim_owner"))
    with session(sim_dsn("sim_owner")) as owner:
        for table in ("journal_lines", "period_balances"):
            renamed = owner.execute(
                sql.SQL("UPDATE public.{} SET legal_entity = %s WHERE legal_entity = %s").format(
                    sql.Identifier(table)
                ),
                (name, "SIM-ENT-B"),
            )
            assert renamed.rowcount > 0
    run = opened_run(capture)
    assert pipeline.capture_run(capture, run, deadline=soon()) is Completeness.COMPLETE
    sealed = seal.seal(capture, run, identity=WORKER, deadline=soon())
    assert name in {t.legal_entity for t in sealed.manifest.batches[0].control_totals}
    manifest = seal.export_landing(capture, sealed, tmp_path / "landing")
    argv = ["batch", str(manifest), "--landing", str(tmp_path / "landing")]
    code, report = run_cli(capsys, *argv, "--trust-key", trusted(kms), "--allow-dev-key")
    assert (code, report["verdict"]) == (0, "VERIFIED")


def test_only_complete_seals(capture: Capture) -> None:
    held = proved_run(capture, frozenset({Fault.DROP_ROW}))
    assert capture.store.latest_state(held)[1] is RunState.HELD
    with pytest.raises(IngestError) as caught:
        seal.seal(capture, held, identity=WORKER, deadline=soon())
    assert caught.value.code is ReasonCode.SEAL_REFUSED
    assert capture.store.snapshot_of(held) is None
    assert capture.store.latest_state(held)[1] is RunState.HELD
    assert "seal" not in audit_kinds(capture)


def test_a_run_not_yet_proved_cannot_seal(capture: Capture) -> None:
    spec = RunSpec(
        run=RunKey(legal_entity=ENTITY, run_id=f"run-{uuid7().hex}"),
        source_id="sim_gl",
        ledger="SIM-GL",
        period="2026-01",
        close_epoch=1,
        valid_from=datetime(2026, 1, 31, 18, 30, tzinfo=UTC),
    )
    run = pipeline.open_run(capture, spec)
    with pytest.raises(IngestError) as caught:
        seal.seal(capture, run, identity=WORKER, deadline=soon())
    assert caught.value.code is ReasonCode.RUN_STATE_REFUSED
    with pytest.raises(IngestError) as late:
        seal.seal(capture, run, identity=WORKER, deadline=CLOCK.now() - timedelta(seconds=1))
    assert late.value.code is ReasonCode.STEP_DEADLINE


def test_manifest_chain_links_to_previous_for_the_source(capture: Capture) -> None:
    first = seal.seal(capture, proved_run(capture), identity=WORKER, deadline=soon())
    second = seal.seal(capture, proved_run(capture), identity=WORKER, deadline=soon())
    assert second.manifest.prev_manifest_sha256 == first.manifest_sha256
    assert (second.manifest.snapshot_version, second.manifest.supersedes) == (2, 1)
    assert capture.store.chain_head(ENTITY, "sim_gl") == second.manifest_sha256


def test_two_seals_cannot_share_a_predecessor(capture: Capture) -> None:
    first = seal.seal(capture, proved_run(capture), identity=WORKER, deadline=soon())
    late = proved_run(capture)
    spec = capture.store.run_spec(late)
    stale = SealRecord(
        spec=spec,
        snapshot_version=1,
        supersedes=None,
        manifest_sha256="ab" * 32,
        prev_manifest_sha256=None,  # what it read before the first seal landed
        object_key="unused",
        version_id="unused",
        batches=(),
    )
    seq = capture.store.latest_state(late)[0]
    audit = AuditEvent("seal", {"t": "lp/audit/seal/1"}, bytes(32))
    with pytest.raises(IngestError) as caught:
        capture.store.record_seal(late, stale, seq=seq + 1, valid_from=CLOCK.now(), audit=audit)
    assert caught.value.code is ReasonCode.SEAL_CONFLICT
    # The database refuses a second successor even from a writer that skips the check.
    with (
        pytest.raises(psycopg.errors.UniqueViolation),
        session(meta_dsn("ingest_app"), capture.store.tenant) as app,
    ):
        app.execute(
            "INSERT INTO ingest.snapshot (tenant_id, legal_entity, run_id, source_id, ledger,"
            " period, close_epoch, snapshot_version, manifest_sha256, prev_manifest_sha256,"
            " valid_from)"
            " VALUES (%s, %s, %s, 'sim_gl', 'SIM-GL', '2026-01', 1, 9, %s, NULL, now())",
            (capture.store.tenant, ENTITY, late.run_id, "cd" * 32),
        )
    assert capture.store.chain_head(ENTITY, "sim_gl") == first.manifest_sha256
    assert capture.store.latest_state(late)[1] is RunState.PROVED


class CrashBeforeRecord(CaptureStore):
    """The real store, but the process "dies" before the first seal transaction."""

    crashed = False

    def record_seal(
        self, run: RunKey, record: SealRecord, *, seq: int, valid_from: datetime, audit: AuditEvent
    ) -> None:
        if not CrashBeforeRecord.crashed:
            CrashBeforeRecord.crashed = True
            raise SystemExit("killed after the manifest was stored")
        super().record_seal(run, record, seq=seq, valid_from=valid_from, audit=audit)


def test_a_crash_after_the_manifest_leaves_no_sealed_row(capture: Capture) -> None:
    run = proved_run(capture)
    crashing = CrashBeforeRecord(meta_dsn("ingest_app"), TenantId(capture.store.tenant))
    capture.store = crashing
    with pytest.raises(SystemExit):
        seal.seal(capture, run, identity=WORKER, deadline=soon())
    assert crashing.snapshot_of(run) is None
    assert crashing.latest_state(run)[1] is RunState.PROVED
    # The retry signs again, finds the manifest stored, and keeps the stored signature.
    sealed = seal.seal(capture, run, identity=WORKER, deadline=soon())
    assert crashing.latest_state(run)[1] is RunState.SEALED
    assert read_signed(capture.objects.get(sealed.object_key, sealed.version_id)) == sealed.signed


# ---------------------------------------------------------------- lpi-verify on a real seal


def test_flipped_byte_fails_and_names_the_batch(
    capture: Capture, kms: DevKms, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sealed = seal.seal(capture, proved_run(capture), identity=WORKER, deadline=soon())
    manifest = seal.export_landing(capture, sealed, tmp_path / "landing")
    argv = ["batch", str(manifest), "--landing", str(tmp_path / "landing")]
    argv += ["--trust-key", trusted(kms), "--allow-dev-key"]
    code, report = run_cli(capsys, *argv)
    assert (code, report["verdict"]) == (0, "VERIFIED")
    (batch,) = sealed.manifest.batches
    objects = sorted(p for p in (tmp_path / "landing" / "objects").rglob("*") if p.is_file())
    assert len(objects) == 2 * 2  # two chunks of 12 lines, and their typed Parquet
    for path in objects:
        original = path.read_bytes()
        # The header and nonce, the ciphertext, and the tag of a sealed object.
        for at in (0, 5, 20, len(original) // 2, len(original) - 1):
            flipped = bytearray(original)
            flipped[at] ^= 0x01
            path.write_bytes(bytes(flipped))
            code, report = run_cli(capsys, *argv)
            assert (code, report["reason"]) == (1, "OBJECT_MISMATCH"), (path.name, at)
            assert report["batch"] == {"object": LINES, "batch_key": batch.batch_key}
        path.write_bytes(original)
    assert run_cli(capsys, *argv)[0] == 0


def test_rebuild_typed_from_original_is_identical(capture: Capture) -> None:
    run = proved_run(capture)
    sealed = seal.seal(capture, run, identity=WORKER, deadline=soon())
    (batch,) = sealed.manifest.batches
    fresh = Capture(**{**capture.__dict__, "core": ReferenceRecordCore(), "_keys": {}})
    rebuilt = seal.rebuild_typed(fresh, run, LINES)
    assert batch.typed.decoder_version == fresh.decoder
    assert seal.logical_sha256(rebuilt) == batch.typed.logical_sha256
    # Logical, not bytewise: the stored Parquet is one encoding of the same rows, and its
    # list columns name their child field differently ("element", not "item").
    first = capture.store.decoded(run, bytes.fromhex(batch.batch_key))[0]
    assert first.typed_key is not None
    assert first.typed_version is not None
    dek = capture.data_key(capture.store.batches(run)[0])
    stored = from_parquet(
        open_chunk(
            capture.objects.get(first.typed_key, first.typed_version),
            dek,
            chunk_aad(first.typed_key, bytes.fromhex(batch.batch_key), 0),
        )
    )
    assert stored.to_pylist() == rebuilt[0].to_pylist()


def test_bundle_from_a_real_seal_verifies_and_resolves_fields(
    capture: Capture, kms: DevKms, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = proved_run(capture)
    sealed = seal.seal(capture, run, identity=WORKER, deadline=soon())
    path = seal.export_bundle(capture, sealed, LINES, 1, tmp_path)
    code, report = run_cli(
        capsys,
        "record",
        str(path),
        "--trust-key",
        trusted(kms),
        "--allow-dev-key",
        "--field",
        "amount",
    )
    assert (code, report["verdict"]) == (0, "VERIFIED")
    assert report["record"] == {
        "object": LINES,
        "pos": 1,
        "batch_key": sealed.manifest.batches[0].batch_key,
    }
    assert report["acting_identity"] == {"kind": "workload", "subject": WORKER.subject}
    # The field's location, applied to the bundle's original bytes, gives the source's bytes.
    bundle = read_bundle(path.read_bytes())
    raw = bytes.fromhex(bundle.record.original_bytes)
    (field,) = cast("list[dict[str, Any]]", report["fields"])
    value = raw[field["offset"] : field["offset"] + field["length"]]
    (span, frame), *_ = split_records(raw, len(CONTRACT.fields), CONTRACT.key_positions)
    assert frame is not None
    assert value == frame.columns[[f.name for f in CONTRACT.fields].index("amount")]
    assert span.native_key.hex() == bundle.record.native_key
    report_record = verify_record(bundle, trusted(kms), allow_dev_key=True)
    assert report_record.pos == 1
    # Only this record's material is in the file: no other salt, and the manifest is shared.
    assert json.loads(path.read_bytes())["signed"]["manifest"] == json.loads(
        manifest_bytes(sealed.manifest)
    )
    # A record of another close is in the batch, but it is not evidence about this close.
    other = seal.export_bundle(capture, sealed, LINES, 9, tmp_path)
    argv = ["record", str(other), "--trust-key", trusted(kms), "--allow-dev-key"]
    code, report = run_cli(capsys, *argv)
    assert (code, report["reason"]) == (1, "RECORD_NOT_IN_CLOSE")
    with pytest.raises(IngestError) as caught:
        seal.export_bundle(capture, sealed, LINES, 12, tmp_path)
    assert caught.value.code is ReasonCode.CHUNK_POSITION_INVALID
    shutil.rmtree(tmp_path)


def test_completeness_is_still_required_after_a_retry(capture: Capture) -> None:
    run = proved_run(capture, frozenset({Fault.NO_TOTALS}))
    assert pipeline.prove(capture, run, deadline=soon()) is Completeness.UNPROVABLE
    with pytest.raises(IngestError) as caught:
        seal.seal(capture, run, identity=WORKER, deadline=soon())
    assert caught.value.code is ReasonCode.SEAL_REFUSED


def test_an_empty_close_seals_and_verifies(
    capture: Capture, kms: DevKms, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = simulate(7, 12, frozenset({Fault.EMPTY_PERIOD}))
    load(ledger, sim_dsn("sim_owner"))
    close = max(ledger.statuses, key=lambda status: status.period)  # closed, nothing in it
    with session(sim_dsn("sim_owner")) as owner:
        owner.execute("DELETE FROM public.journal_lines")
        owner.execute("DELETE FROM public.period_balances")
    spec = RunSpec(
        run=RunKey(legal_entity=LegalEntity(close.legal_entity), run_id=f"run-{uuid7().hex}"),
        source_id="sim_gl",
        ledger=close.ledger,
        period=close.period,
        close_epoch=1,
        valid_from=datetime(2026, 1, 31, 18, 30, tzinfo=UTC),
    )
    run = pipeline.open_run(capture, spec)
    assert pipeline.capture_run(capture, run, deadline=soon()) is Completeness.COMPLETE
    sealed = seal.seal(capture, run, identity=WORKER, deadline=soon())
    (batch,) = sealed.manifest.batches
    assert batch.record_count == 0
    assert batch.typed.logical_sha256 == seal.logical_sha256([])
    assert batch.typed.decoder_version == capture.decoder
    manifest = seal.export_landing(capture, sealed, tmp_path)
    code, report = run_cli(
        capsys,
        "batch",
        str(manifest),
        "--landing",
        str(tmp_path),
        "--trust-key",
        trusted(kms),
        "--allow-dev-key",
    )
    assert (code, report["batches"]) == (
        0,
        [{"object": LINES, "batch_key": batch.batch_key, "objects": 0, "records": 0}],
    )


def test_rebuild_and_export_refuse_what_the_seal_did_not_record(
    capture: Capture, tmp_path: Path
) -> None:
    run = proved_run(capture)
    sealed = seal.seal(capture, run, identity=WORKER, deadline=soon())
    for call in (
        lambda: seal.rebuild_typed(capture, run, "no_such_object"),
        lambda: seal.export_bundle(capture, sealed, "no_such_object", 0, tmp_path),
    ):
        with pytest.raises(IngestError) as caught:
            call()
        assert caught.value.code is ReasonCode.SOURCE_REQUEST_INVALID
    other_decoder = Capture(**{**capture.__dict__, "decoder": "rust-core/1"})
    with pytest.raises(IngestError) as caught:
        seal.rebuild_typed(other_decoder, run, LINES)
    assert caught.value.code is ReasonCode.CAPTURE_INCONSISTENT
    changed = CONTRACT.model_copy(update={"version": 2})
    other_contract = Capture(**{**capture.__dict__, "contracts": {LINES: changed}})
    with pytest.raises(IngestError) as caught:
        seal.export_bundle(other_contract, sealed, LINES, 0, tmp_path)
    assert caught.value.code is ReasonCode.CAPTURE_INCONSISTENT
