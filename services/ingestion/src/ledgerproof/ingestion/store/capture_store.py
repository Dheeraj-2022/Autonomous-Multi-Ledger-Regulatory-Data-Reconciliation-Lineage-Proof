"""What a capture records in Postgres (``0002_capture.sql``), on top of ``MetadataStore``.

Every write is insert-once: a retry that finds its row already there returns the stored row,
and a stored row that differs from the retry's is ``CAPTURE_INCONSISTENT``. A write and its
audit event share one transaction, so neither exists without the other (I-4, I-5).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

import psycopg
from psycopg import sql

from ledgerproof.core.canonical import CanonicalValue, canonical_bytes
from ledgerproof.ingestion.connector.base import Cut
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.states import Completeness, CutStrength, Independence, RunState
from ledgerproof.ingestion.store.metadata import MetadataStore, RunKey, aware
from ledgerproof.ingestion.types import checked_identifier

_STATE_FETCH: Final = (
    "SELECT seq, state FROM ingest.run_event WHERE run_id = %s AND legal_entity = %s"
    " ORDER BY seq DESC LIMIT 1"
)


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """An audit chain entry written with the row it describes."""

    kind: str
    payload: Mapping[str, CanonicalValue]
    event_key: bytes


@dataclass(frozen=True, slots=True)
class RunSpec:
    """The close a run captures."""

    run: RunKey
    source_id: str
    ledger: str
    period: str
    close_epoch: int
    valid_from: datetime


@dataclass(frozen=True, slots=True)
class BatchRecord:
    object_name: str
    batch_key: bytes
    contract_version: int
    schema_fingerprint: str
    wrapped_dek: bytes = field(repr=False)
    kms_key_id: str
    kms_key_class: str
    totals_offered: bool


@dataclass(frozen=True, slots=True)
class LandedRecord:
    batch_key: bytes
    seq: int
    chunk_key: bytes
    first_pos: int
    record_count: int
    byte_count: int
    content_sha256: str = field(repr=False)
    last_key_sealed: bytes = field(repr=False)
    object_key: str
    version_id: str
    ciphertext_length: int


@dataclass(frozen=True, slots=True)
class BatchEnd:
    batch_key: bytes
    chunk_count: int
    record_count: int
    control_totals: bytes = field(repr=False)  # canonical JSON


@dataclass(frozen=True, slots=True)
class DecodedRecord:
    batch_key: bytes
    seq: int
    outcome: str  # DECODED or QUARANTINED
    reason_code: str | None
    record_count: int
    row_count: int
    reject_count: int
    rejects: bytes = field(repr=False)  # canonical JSON: position, code, field
    leaf_hashes: bytes = field(repr=False)
    typed_key: str | None
    typed_version: str | None
    captured_totals: bytes = field(repr=False)  # canonical JSON
    decoder: str


@dataclass(frozen=True, slots=True)
class ProofRecord:
    batch_key: bytes
    record_count: int
    merkle_root: bytes
    verdict: Completeness
    reason: str
    grade: Independence | None
    rejected: int
    quarantined: int
    verdict_json: bytes


@dataclass(frozen=True, slots=True)
class Quarantine:
    reason_code: str
    vault_ref: str
    contract_version: int


@dataclass(frozen=True, slots=True)
class SnapshotRef:
    """A sealed snapshot and where its signed manifest is stored."""

    manifest_sha256: str
    object_key: str
    version_id: str
    snapshot_version: int


@dataclass(frozen=True, slots=True)
class BatchSeal:
    batch_key: bytes
    capture_log_sha256: str
    log_key: str
    log_version: str


@dataclass(frozen=True, slots=True)
class SealRecord:
    """What one seal writes. ``supersedes`` and ``prev_manifest_sha256`` are what the sealer
    saw; the write is refused if either changed since (``SEAL_CONFLICT``).
    """

    spec: RunSpec
    snapshot_version: int
    supersedes: int | None
    manifest_sha256: str
    prev_manifest_sha256: str | None
    object_key: str
    version_id: str
    batches: tuple[BatchSeal, ...]


def _hex(value: bytes) -> str:
    return value.hex()


class CaptureStore(MetadataStore):
    """``MetadataStore`` with the capture's own records. One tenant, like its parent."""

    @property
    def tenant(self) -> str:
        return self._tenant

    # ---------------------------------------------------------------- helpers

    def _insert_once(
        self,
        connection: psycopg.Connection,
        table: str,
        row: Mapping[str, object],
        key: Sequence[str],
    ) -> tuple[bool, dict[str, object]]:
        """Insert ``row`` unless its key is taken; return whether it was, and the stored row.

        ``valid_from`` is the first writer's: a retry does not change it, so it is not compared.
        """
        values = {"tenant_id": self._tenant, **row}
        name = sql.Identifier(*table.split("."))
        inserted = connection.execute(
            sql.SQL("INSERT INTO {} ({}) VALUES ({}) ON CONFLICT DO NOTHING").format(
                name,
                sql.SQL(", ").join(map(sql.Identifier, values)),
                sql.SQL(", ").join(sql.Placeholder() * len(values)),
            ),
            list(values.values()),
        )
        if inserted.rowcount == 1:
            return True, dict(row)
        compared = [column for column in row if column != "valid_from"]
        stored = connection.execute(
            sql.SQL("SELECT {} FROM {} WHERE {}").format(
                sql.SQL(", ").join(map(sql.Identifier, compared)),
                name,
                sql.SQL(" AND ").join(sql.SQL("{} = %s").format(sql.Identifier(k)) for k in key),
            ),
            [row[k] for k in key],
        ).fetchone()
        if stored is None:  # the conflict was on another key
            raise IngestError(ReasonCode.CAPTURE_INCONSISTENT, table=table)
        return False, dict(zip(compared, stored, strict=True))

    def _same(self, table: str, row: Mapping[str, object], stored: Mapping[str, object]) -> None:
        if any(stored[column] != row[column] for column in stored):
            raise IngestError(ReasonCode.CAPTURE_INCONSISTENT, table=table)

    def _audit(self, connection: psycopg.Connection, event: AuditEvent) -> None:
        connection.execute(
            "SELECT audit.append(%s, %s, %s)",
            (checked_identifier(event.kind), canonical_bytes(event.payload), event.event_key.hex()),
        )

    def _write(
        self,
        table: str,
        row: Mapping[str, object],
        key: Sequence[str],
        audit: AuditEvent | None = None,
    ) -> None:
        with self._transaction() as connection:
            inserted, stored = self._insert_once(connection, table, row, key)
            if not inserted:
                self._same(table, row, stored)
            if audit is not None:
                self._audit(connection, audit)

    # ---------------------------------------------------------------- runs

    def open_run(self, spec: RunSpec) -> RunKey:
        """The close epoch, the run and its ``DETECTED`` event; each only if not there yet."""
        run = spec.run
        scope = {
            "legal_entity": checked_identifier(run.legal_entity),
            "source_id": checked_identifier(spec.source_id),
            "ledger": checked_identifier(spec.ledger),
            "period": checked_identifier(spec.period),
            "close_epoch": spec.close_epoch,
        }
        moment = aware(spec.valid_from)
        with self._transaction() as connection:
            self._insert_once(
                connection,
                "ingest.close_epoch",
                {**scope, "valid_from": moment},
                ["legal_entity", "source_id", "ledger", "period", "close_epoch"],
            )
            row = {**scope, "run_id": checked_identifier(run.run_id), "valid_from": moment}
            inserted, stored = self._insert_once(connection, "ingest.run", row, ["run_id"])
            if not inserted:
                self._same("ingest.run", row, stored)
            event = {
                "legal_entity": run.legal_entity,
                "run_id": run.run_id,
                "seq": 1,
                "state": RunState.DETECTED.value,
                "valid_from": moment,
            }
            self._insert_once(connection, "ingest.run_event", event, ["run_id", "seq"])
        return run

    def run_spec(self, run: RunKey) -> RunSpec:
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT source_id, ledger, period, close_epoch, valid_from FROM ingest.run"
                " WHERE run_id = %s AND legal_entity = %s",
                (run.run_id, run.legal_entity),
            ).fetchone()
        if row is None:
            raise IngestError(ReasonCode.PARENT_ROW_MISSING, run_id=run.run_id)
        return RunSpec(run, str(row[0]), str(row[1]), str(row[2]), int(row[3]), row[4])

    def latest_state(self, run: RunKey) -> tuple[int, RunState]:
        """The run's last recorded event, whenever it was recorded: what a step acts on."""
        with self._transaction() as connection:
            row = connection.execute(_STATE_FETCH, (run.run_id, run.legal_entity)).fetchone()
        if row is None:
            raise IngestError(ReasonCode.PARENT_ROW_MISSING, run_id=run.run_id)
        return int(row[0]), RunState(row[1])

    # ---------------------------------------------------------------- the cut

    def record_cut(self, run: RunKey, cut: Cut, *, valid_from: datetime) -> Cut:
        """Keep the run's one cut. If another writer kept one first, that one is returned."""
        row = {
            "legal_entity": run.legal_entity,
            "run_id": run.run_id,
            "cut_kind": checked_identifier(cut.kind),
            "cut_value": cut.value,
            "cut_strength": cut.strength.value,
            "valid_from": aware(valid_from),
        }
        with self._transaction() as connection:
            _, stored = self._insert_once(connection, "ingest.run_cut", row, ["run_id"])
        return Cut(
            kind=str(stored["cut_kind"]),
            value=str(stored["cut_value"]),
            strength=CutStrength(str(stored["cut_strength"])),
        )

    def cut(self, run: RunKey) -> Cut | None:
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT cut_kind, cut_value, cut_strength FROM ingest.run_cut WHERE run_id = %s",
                (run.run_id,),
            ).fetchone()
        if row is None:
            return None
        return Cut(kind=str(row[0]), value=str(row[1]), strength=CutStrength(row[2]))

    # ---------------------------------------------------------------- batches

    def record_batch(self, run: RunKey, batch: BatchRecord, *, valid_from: datetime) -> BatchRecord:
        """The batch and its key material, together. A batch already kept is returned as kept."""
        moment = aware(valid_from)
        common = {"legal_entity": run.legal_entity, "run_id": run.run_id}
        with self._transaction() as connection:
            parent = {
                **common,
                "object_name": checked_identifier(batch.object_name),
                "batch_key": _hex(batch.batch_key),
                "valid_from": moment,
            }
            inserted, stored = self._insert_once(
                connection, "ingest.batch", parent, ["run_id", "object_name"]
            )
            if not inserted:
                self._same("ingest.batch", parent, stored)
            row = {
                **common,
                "batch_key": _hex(batch.batch_key),
                "object_name": batch.object_name,
                "contract_version": batch.contract_version,
                "schema_fingerprint": batch.schema_fingerprint,
                "wrapped_dek": batch.wrapped_dek,
                "kms_key_id": checked_identifier(batch.kms_key_id),
                "kms_key_class": batch.kms_key_class,
                "totals_offered": batch.totals_offered,
                "valid_from": moment,
            }
            _, kept = self._insert_once(
                connection, "ingest.batch_capture", row, ["run_id", "batch_key"]
            )
        return _batch(kept)

    def batches(self, run: RunKey) -> list[BatchRecord]:
        with self._transaction() as connection:
            cursor = connection.execute(
                "SELECT batch_key, object_name, contract_version, schema_fingerprint, wrapped_dek,"
                " kms_key_id, kms_key_class, totals_offered FROM ingest.batch_capture"
                " WHERE run_id = %s ORDER BY object_name",
                (run.run_id,),
            )
            names = [column.name for column in cursor.description or ()]
            return [_batch(dict(zip(names, row, strict=True))) for row in cursor.fetchall()]

    # ---------------------------------------------------------------- landed chunks

    def record_landed(
        self, run: RunKey, chunk: LandedRecord, *, valid_from: datetime, audit: AuditEvent
    ) -> None:
        """The chunk (0001) and where it landed (0002), with the audit event, at once."""
        moment = aware(valid_from)
        with self._transaction() as connection:
            parent = {
                "legal_entity": run.legal_entity,
                "chunk_key": _hex(chunk.chunk_key),
                "batch_key": _hex(chunk.batch_key),
                "partition_no": chunk.seq,
                "content_sha256": chunk.content_sha256,
                "record_count": chunk.record_count,
                "byte_count": chunk.byte_count,
                "valid_from": moment,
            }
            inserted, stored = self._insert_once(connection, "ingest.chunk", parent, ["chunk_key"])
            if not inserted:
                self._same("ingest.chunk", parent, stored)
            row = {
                "legal_entity": run.legal_entity,
                "run_id": run.run_id,
                "batch_key": _hex(chunk.batch_key),
                "seq": chunk.seq,
                "chunk_key": _hex(chunk.chunk_key),
                "first_pos": chunk.first_pos,
                "record_count": chunk.record_count,
                "last_key_sealed": chunk.last_key_sealed,
                "object_key": chunk.object_key,
                "version_id": chunk.version_id,
                "ciphertext_length": chunk.ciphertext_length,
                "valid_from": moment,
            }
            inserted, stored = self._insert_once(
                connection, "ingest.chunk_capture", row, ["run_id", "batch_key", "seq"]
            )
            if not inserted:
                # The sealed key has a fresh nonce each time; its chunk's content was compared.
                self._same(
                    "ingest.chunk_capture",
                    {**row, "last_key_sealed": None},
                    {**stored, "last_key_sealed": None},
                )
            self._audit(connection, audit)

    def landed(self, run: RunKey, batch_key: bytes) -> list[LandedRecord]:
        with self._transaction() as connection:
            rows = connection.execute(
                "SELECT l.seq, l.chunk_key, l.first_pos, l.record_count, c.byte_count,"
                " c.content_sha256, l.last_key_sealed, l.object_key, l.version_id,"
                " l.ciphertext_length FROM ingest.chunk_capture AS l"
                " JOIN ingest.chunk AS c ON c.tenant_id = l.tenant_id AND c.chunk_key = l.chunk_key"
                " WHERE l.run_id = %s AND l.batch_key = %s ORDER BY l.seq",
                (run.run_id, _hex(batch_key)),
            ).fetchall()
        return [
            LandedRecord(
                batch_key=batch_key,
                seq=int(seq),
                chunk_key=bytes.fromhex(chunk_key),
                first_pos=int(first),
                record_count=int(records),
                byte_count=int(size),
                content_sha256=str(digest),
                last_key_sealed=bytes(sealed),
                object_key=str(key),
                version_id=str(version),
                ciphertext_length=int(length),
            )
            for seq, chunk_key, first, records, size, digest, sealed, key, version, length in rows
        ]

    # ---------------------------------------------------------------- batch ends

    def record_batch_end(
        self, run: RunKey, end: BatchEnd, *, valid_from: datetime, audit: AuditEvent
    ) -> None:
        row = {
            "legal_entity": run.legal_entity,
            "run_id": run.run_id,
            "batch_key": _hex(end.batch_key),
            "chunk_count": end.chunk_count,
            "record_count": end.record_count,
            "control_totals": end.control_totals,
            "valid_from": aware(valid_from),
        }
        self._write("ingest.batch_end", row, ["run_id", "batch_key"], audit)

    def batch_end(self, run: RunKey, batch_key: bytes) -> BatchEnd | None:
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT chunk_count, record_count, control_totals FROM ingest.batch_end"
                " WHERE run_id = %s AND batch_key = %s",
                (run.run_id, _hex(batch_key)),
            ).fetchone()
        if row is None:
            return None
        return BatchEnd(batch_key, int(row[0]), int(row[1]), bytes(row[2]))

    # ---------------------------------------------------------------- decoded chunks

    def record_decoded(
        self,
        run: RunKey,
        decoded: DecodedRecord,
        *,
        valid_from: datetime,
        audit: AuditEvent,
        quarantine: Quarantine | None = None,
    ) -> DecodedRecord:
        """The decode of one chunk; a quarantine row with it, written only the first time."""
        moment = aware(valid_from)
        row = {
            "legal_entity": run.legal_entity,
            "run_id": run.run_id,
            "batch_key": _hex(decoded.batch_key),
            "seq": decoded.seq,
            "outcome": decoded.outcome,
            "reason_code": decoded.reason_code,
            "record_count": decoded.record_count,
            "row_count": decoded.row_count,
            "reject_count": decoded.reject_count,
            "rejects": decoded.rejects,
            "leaf_hashes": decoded.leaf_hashes,
            "typed_key": decoded.typed_key,
            "typed_version": decoded.typed_version,
            "captured_totals": decoded.captured_totals,
            "decoder": decoded.decoder,
            "valid_from": moment,
        }
        with self._transaction() as connection:
            inserted, stored = self._insert_once(
                connection, "ingest.chunk_decode", row, ["run_id", "batch_key", "seq"]
            )
            if inserted and quarantine is not None:
                connection.execute(
                    "INSERT INTO ingest.quarantine_item (tenant_id, legal_entity, run_id,"
                    " batch_key, reason_code, vault_ref, contract_version, valid_from)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        self._tenant,
                        run.legal_entity,
                        run.run_id,
                        _hex(decoded.batch_key),
                        checked_identifier(quarantine.reason_code),
                        quarantine.vault_ref,
                        quarantine.contract_version,
                        moment,
                    ),
                )
            if inserted:
                self._audit(connection, audit)
        return decoded if inserted else _decoded(decoded.batch_key, decoded.seq, stored)

    def decoded(self, run: RunKey, batch_key: bytes) -> list[DecodedRecord]:
        with self._transaction() as connection:
            cursor = connection.execute(
                "SELECT seq, outcome, reason_code, record_count, row_count, reject_count, rejects,"
                " leaf_hashes, typed_key, typed_version, captured_totals, decoder"
                " FROM ingest.chunk_decode WHERE run_id = %s AND batch_key = %s ORDER BY seq",
                (run.run_id, _hex(batch_key)),
            )
            names = [column.name for column in cursor.description or ()]
            rows = [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
        return [_decoded(batch_key, int(str(row["seq"])), row) for row in rows]

    def quarantine_count(self, run: RunKey) -> int:
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT count(*) FROM ingest.quarantine_item WHERE run_id = %s", (run.run_id,)
            ).fetchone()
        return 0 if row is None else int(row[0])

    # ---------------------------------------------------------------- proofs

    def record_proof(
        self, run: RunKey, proof: ProofRecord, *, valid_from: datetime, audit: AuditEvent
    ) -> None:
        row = {
            "legal_entity": run.legal_entity,
            "run_id": run.run_id,
            "batch_key": _hex(proof.batch_key),
            "record_count": proof.record_count,
            "merkle_root": _hex(proof.merkle_root),
            "verdict": proof.verdict.value,
            "reason": proof.reason,
            "grade": None if proof.grade is None else proof.grade.value,
            "rejected": proof.rejected,
            "quarantined": proof.quarantined,
            "verdict_json": proof.verdict_json,
            "valid_from": aware(valid_from),
        }
        self._write("ingest.batch_proof", row, ["run_id", "batch_key"], audit)

    def proof(self, run: RunKey, batch_key: bytes) -> ProofRecord | None:
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT record_count, merkle_root, verdict, reason, grade, rejected, quarantined,"
                " verdict_json FROM ingest.batch_proof WHERE run_id = %s AND batch_key = %s",
                (run.run_id, _hex(batch_key)),
            ).fetchone()
        if row is None:
            return None
        records, root, verdict, reason, grade, rejected, quarantined, body = row
        return ProofRecord(
            batch_key=batch_key,
            record_count=int(records),
            merkle_root=bytes.fromhex(root),
            verdict=Completeness(verdict),
            reason=str(reason),
            grade=None if grade is None else Independence(grade),
            rejected=int(rejected),
            quarantined=int(quarantined),
            verdict_json=bytes(body),
        )

    # ---------------------------------------------------------------- software and timing

    def record_software(
        self, run: RunKey, *, connector: str, record_core: str, valid_from: datetime
    ) -> None:
        """The connector and record core a run used, recorded once when it is pinned."""
        row = {
            "legal_entity": run.legal_entity,
            "run_id": run.run_id,
            "connector": connector,
            "record_core": record_core,
            "valid_from": aware(valid_from),
        }
        self._write("ingest.run_software", row, ["run_id"])

    def software(self, run: RunKey) -> tuple[str, str] | None:
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT connector, record_core FROM ingest.run_software WHERE run_id = %s",
                (run.run_id,),
            ).fetchone()
        return None if row is None else (str(row[0]), str(row[1]))

    def capture_window(self, run: RunKey) -> tuple[datetime, datetime]:
        """From the cut's recording to the last batch proof: the capture the manifest signs."""
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT (SELECT valid_from FROM ingest.run_cut WHERE run_id = %s),"
                " (SELECT max(valid_from) FROM ingest.batch_proof WHERE run_id = %s)",
                (run.run_id, run.run_id),
            ).fetchone()
        if row is None or row[0] is None or row[1] is None:
            raise IngestError(ReasonCode.CAPTURE_INCONSISTENT, run_id=run.run_id)
        return row[0], row[1]

    # ---------------------------------------------------------------- snapshots

    def snapshot_of(self, run: RunKey) -> SnapshotRef | None:
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT s.manifest_sha256, o.object_key, o.version_id, s.snapshot_version"
                " FROM ingest.snapshot AS s JOIN ingest.snapshot_object AS o"
                " ON o.tenant_id = s.tenant_id AND o.run_id = s.run_id WHERE s.run_id = %s",
                (run.run_id,),
            ).fetchone()
        if row is None:
            return None
        return SnapshotRef(str(row[0]), str(row[1]), str(row[2]), int(row[3]))

    def batch_seals(self, run: RunKey) -> list[BatchSeal]:
        with self._transaction() as connection:
            rows = connection.execute(
                "SELECT batch_key, capture_log_sha256, log_key, log_version FROM ingest.batch_seal"
                " WHERE run_id = %s ORDER BY batch_key",
                (run.run_id,),
            ).fetchall()
        return [BatchSeal(bytes.fromhex(k), str(d), str(key), str(v)) for k, d, key, v in rows]

    def chain_head(self, legal_entity: str, source_id: str) -> str | None:
        """The last manifest sealed for this entity and source: the one nothing follows."""
        with self._transaction() as connection:
            return self._head(connection, legal_entity, source_id)

    def latest_version(self, spec: RunSpec) -> int | None:
        """The highest snapshot version of the run's close, if any was sealed."""
        with self._transaction() as connection:
            return self._latest(connection, spec)

    def _head(
        self, connection: psycopg.Connection, legal_entity: str, source_id: str
    ) -> str | None:
        rows = connection.execute(
            "SELECT s.manifest_sha256 FROM ingest.snapshot AS s"
            " WHERE s.legal_entity = %s AND s.source_id = %s AND NOT EXISTS ("
            " SELECT 1 FROM ingest.snapshot AS n WHERE n.tenant_id = s.tenant_id"
            " AND n.legal_entity = s.legal_entity AND n.source_id = s.source_id"
            " AND n.prev_manifest_sha256 = s.manifest_sha256)",
            (legal_entity, source_id),
        ).fetchall()
        if len(rows) > 1:  # the unique successor index makes this impossible
            raise IngestError(ReasonCode.CAPTURE_INCONSISTENT, source=source_id)
        return str(rows[0][0]) if rows else None

    def _latest(self, connection: psycopg.Connection, spec: RunSpec) -> int | None:
        row = connection.execute(
            "SELECT max(snapshot_version) FROM ingest.snapshot WHERE legal_entity = %s"
            " AND source_id = %s AND ledger = %s AND period = %s AND close_epoch = %s",
            (spec.run.legal_entity, spec.source_id, spec.ledger, spec.period, spec.close_epoch),
        ).fetchone()
        return None if row is None or row[0] is None else int(row[0])

    def record_seal(
        self, run: RunKey, seal: SealRecord, *, seq: int, valid_from: datetime, audit: AuditEvent
    ) -> None:
        """The snapshot, its manifest's location, each batch's capture log, the audit entry and
        the ``SEALED`` event: one transaction. Seals of one source are serialised, and each
        must extend the chain it read: otherwise ``SEAL_CONFLICT`` and nothing is written.
        """
        spec = seal.spec
        moment = aware(valid_from)
        lock = f"lp/l01/seal/{self._tenant}/{run.legal_entity}/{spec.source_id}"
        with self._transaction() as connection:
            connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (lock,))
            if (
                self._head(connection, run.legal_entity, spec.source_id)
                != seal.prev_manifest_sha256
                or self._latest(connection, spec) != seal.supersedes
            ):
                raise IngestError(ReasonCode.SEAL_CONFLICT, run_id=run.run_id)
            common = {
                "tenant_id": self._tenant,
                "legal_entity": run.legal_entity,
                "run_id": run.run_id,
            }
            rows: list[tuple[str, dict[str, object]]] = [
                (
                    "ingest.snapshot",
                    {
                        **common,
                        "source_id": spec.source_id,
                        "ledger": spec.ledger,
                        "period": spec.period,
                        "close_epoch": spec.close_epoch,
                        "snapshot_version": seal.snapshot_version,
                        "supersedes": seal.supersedes,
                        "manifest_sha256": seal.manifest_sha256,
                        "prev_manifest_sha256": seal.prev_manifest_sha256,
                        "valid_from": moment,
                    },
                ),
                (
                    "ingest.snapshot_object",
                    {
                        **common,
                        "manifest_sha256": seal.manifest_sha256,
                        "object_key": seal.object_key,
                        "version_id": seal.version_id,
                        "valid_from": moment,
                    },
                ),
                *(
                    (
                        "ingest.batch_seal",
                        {
                            **common,
                            "batch_key": _hex(b.batch_key),
                            "capture_log_sha256": b.capture_log_sha256,
                            "log_key": b.log_key,
                            "log_version": b.log_version,
                            "valid_from": moment,
                        },
                    )
                    for b in seal.batches
                ),
                (
                    "ingest.run_event",
                    {**common, "seq": seq, "state": RunState.SEALED.value, "valid_from": moment},
                ),
            ]
            try:
                for table, row in rows:
                    connection.execute(
                        sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                            sql.Identifier(*table.split(".")),
                            sql.SQL(", ").join(map(sql.Identifier, row)),
                            sql.SQL(", ").join(sql.Placeholder() * len(row)),
                        ),
                        list(row.values()),
                    )
            except psycopg.errors.UniqueViolation:
                raise IngestError(ReasonCode.SEAL_CONFLICT, run_id=run.run_id) from None
            self._audit(connection, audit)


def _blob(value: object) -> bytes:
    if not isinstance(value, bytes | bytearray | memoryview):
        raise IngestError(ReasonCode.CAPTURE_INCONSISTENT)
    return bytes(value)


def _batch(row: Mapping[str, object]) -> BatchRecord:
    return BatchRecord(
        object_name=str(row["object_name"]),
        batch_key=bytes.fromhex(str(row["batch_key"])),
        contract_version=int(str(row["contract_version"])),
        schema_fingerprint=str(row["schema_fingerprint"]),
        wrapped_dek=_blob(row["wrapped_dek"]),
        kms_key_id=str(row["kms_key_id"]),
        kms_key_class=str(row["kms_key_class"]),
        totals_offered=bool(row["totals_offered"]),
    )


def _decoded(batch_key: bytes, seq: int, row: Mapping[str, object]) -> DecodedRecord:
    def text(name: str) -> str | None:
        value = row[name]
        return None if value is None else str(value)

    def blob(name: str) -> bytes:
        return _blob(row[name])

    return DecodedRecord(
        batch_key=batch_key,
        seq=seq,
        outcome=str(row["outcome"]),
        reason_code=text("reason_code"),
        record_count=int(str(row["record_count"])),
        row_count=int(str(row["row_count"])),
        reject_count=int(str(row["reject_count"])),
        rejects=blob("rejects"),
        leaf_hashes=blob("leaf_hashes"),
        typed_key=text("typed_key"),
        typed_version=text("typed_version"),
        captured_totals=blob("captured_totals"),
        decoder=str(row["decoder"]),
    )


__all__ = [
    "AuditEvent",
    "BatchEnd",
    "BatchRecord",
    "BatchSeal",
    "CaptureStore",
    "DecodedRecord",
    "LandedRecord",
    "ProofRecord",
    "Quarantine",
    "RunSpec",
    "SealRecord",
    "SnapshotRef",
]
