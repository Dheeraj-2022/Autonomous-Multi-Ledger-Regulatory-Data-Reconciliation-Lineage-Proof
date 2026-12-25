"""The authoritative run state and the audit chain, in Postgres.

Every call is one short transaction on its own connection, scoped to one tenant, so a store is
safe to share between threads. Rows are only inserted. No "now" is read here: callers pass
every business time and both as-of times (I-3). Errors carry reason codes and identifiers,
never a row, a statement or the DSN.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Final

import psycopg
from pydantic import SecretStr

from ledgerproof.core.canonical import CanonicalValue, canonical_bytes
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.states import RunState
from ledgerproof.ingestion.store.settings import CONNECT_TIMEOUT_S
from ledgerproof.ingestion.types import LegalEntity, TenantId, checked_identifier

_STATEMENT_TIMEOUT: Final = "30s"
_GENESIS: Final = "0" * 64
_CHAIN_FETCH: Final = 500
# SQLSTATEs raised by the migration's own functions.
_REFUSALS: Final = {
    "LP001": ReasonCode.ILLEGAL_TRANSITION,
    "LP003": ReasonCode.AUDIT_PAYLOAD_REFUSED,
    "LP005": ReasonCode.AUDIT_KEY_CONFLICT,
    "23503": ReasonCode.PARENT_ROW_MISSING,
}


@dataclass(frozen=True, slots=True)
class RunKey:
    legal_entity: LegalEntity
    run_id: str


@dataclass(frozen=True, slots=True)
class RunVersion:
    """A run's state as of the two times asked.

    ``system_to`` is None if nothing had replaced it by ``as_of_system``. ``system_from`` is
    when the row was inserted, which is a little before it was committed and visible.
    """

    run: RunKey
    seq: int
    state: RunState
    valid_from: datetime
    system_from: datetime
    system_to: datetime | None


def _aware(moment: datetime) -> datetime:
    """A time without a zone would be read in the server's zone: refuse it."""
    if moment.utcoffset() is None:
        raise IngestError(ReasonCode.TIMESTAMP_NOT_AWARE)
    return moment


class MetadataStore:
    def __init__(self, dsn: SecretStr, tenant: TenantId) -> None:
        self._dsn = dsn
        self._tenant = checked_identifier(tenant)

    @contextmanager
    def _transaction(self) -> Iterator[psycopg.Connection]:
        """Commits on a clean exit, rolls back otherwise."""
        try:
            with psycopg.connect(
                self._dsn.get_secret_value(), connect_timeout=CONNECT_TIMEOUT_S
            ) as connection:
                connection.execute(
                    "SELECT set_config('statement_timeout', %s, true),"
                    " set_config('ledgerproof.tenant_id', %s, true)",
                    (_STATEMENT_TIMEOUT, self._tenant),
                )
                yield connection
        except psycopg.Error as error:
            state = error.sqlstate or "none"
            code = _REFUSALS.get(state)
            if code is not None:
                raise IngestError(code) from None
            raise IngestError(ReasonCode.METADATA_STORE_FAILED, sqlstate=state) from None

    def append_event(self, run: RunKey, seq: int, state: RunState, *, valid_from: datetime) -> None:
        """Record event ``seq`` of a run. The database judges the transition.

        ``SEQUENCE_TAKEN`` means another writer recorded that ``seq`` first.
        """
        row = (
            self._tenant,
            checked_identifier(run.legal_entity),
            checked_identifier(run.run_id),
            seq,
            state.value,
            _aware(valid_from),
        )
        with self._transaction() as connection:
            try:
                connection.execute(
                    "INSERT INTO ingest.run_event"
                    " (tenant_id, legal_entity, run_id, seq, state, valid_from)"
                    " VALUES (%s, %s, %s, %s, %s, %s)",
                    row,
                )
            except psycopg.errors.UniqueViolation:
                raise IngestError(ReasonCode.SEQUENCE_TAKEN, run_id=run.run_id) from None

    def record_chunk(
        self,
        *,
        legal_entity: LegalEntity,
        chunk_key: bytes,
        batch_key: bytes,
        partition: int,
        content_sha256: bytes,
        record_count: int,
        byte_count: int,
        valid_from: datetime,
    ) -> bool:
        """Checkpoint a durable chunk. False when this same chunk was already recorded.

        ``CHUNK_CONFLICT`` means the key is taken by a chunk that differs.
        """
        row = (
            self._tenant,
            checked_identifier(legal_entity),
            chunk_key.hex(),
            batch_key.hex(),
            partition,
            content_sha256.hex(),
            record_count,
            byte_count,
            _aware(valid_from),
        )
        with self._transaction() as connection:
            cursor = connection.execute(
                "INSERT INTO ingest.chunk (tenant_id, legal_entity, chunk_key, batch_key,"
                " partition_no, content_sha256, record_count, byte_count, valid_from)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (tenant_id, chunk_key) DO NOTHING",
                row,
            )
            if cursor.rowcount == 1:
                return True
            stored = connection.execute(
                "SELECT legal_entity, batch_key, partition_no, content_sha256, record_count,"
                " byte_count FROM ingest.chunk WHERE chunk_key = %s",
                (chunk_key.hex(),),
            ).fetchone()
        # row is the tenant, then the stored columns with the key second, then valid_from.
        if stored != (row[1], *row[3:8]):
            raise IngestError(ReasonCode.CHUNK_CONFLICT)
        return False

    def current_run(
        self, run: RunKey, *, as_of_valid: datetime, as_of_system: datetime
    ) -> RunVersion | None:
        """The run's latest event that was both in effect and recorded by the times given."""
        parameters = (
            checked_identifier(run.run_id),
            _aware(as_of_valid),
            _aware(as_of_system),
            checked_identifier(run.legal_entity),
        )
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT seq, state, valid_from, system_from, system_to"
                " FROM ingest.run_version(%s, %s, %s) WHERE legal_entity = %s",
                parameters,
            ).fetchone()
        if row is None:
            return None
        seq, state, valid_from, system_from, system_to = row
        return RunVersion(
            run=run,
            seq=seq,
            state=RunState(state),
            valid_from=valid_from.astimezone(UTC),
            system_from=system_from.astimezone(UTC),
            system_to=None if system_to is None else system_to.astimezone(UTC),
        )

    def append_audit(
        self, kind: str, payload: Mapping[str, CanonicalValue], *, event_key: bytes
    ) -> str:
        """Append to the tenant's chain and return the row hash (I-5).

        ``payload["t"]`` must be ``lp/audit/<kind>/<version>``. ``event_key`` is a SHA-256 that
        identifies the event, derived from its content so that a retry computes it again (I-4).
        A known key returns the hash already recorded; with another payload it is refused
        with ``AUDIT_KEY_CONFLICT``.
        """
        body = canonical_bytes(payload)
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT audit.append(%s, %s, %s)",
                (checked_identifier(kind), body, event_key.hex()),
            ).fetchone()
        assert row is not None  # noqa: S101 (a scalar SELECT returns one row)
        return str(row[0])

    def chain_is_intact(self) -> bool:
        """Recompute the tenant's whole chain here, independently of the SQL that wrote it.

        This cannot see rows cut off the end of the chain: that needs the signed daily anchor.
        """
        previous = _GENESIS
        expected_seq = 0
        with self._transaction() as connection, connection.cursor(name="audit_chain") as cursor:
            cursor.itersize = _CHAIN_FETCH
            cursor.execute(
                "SELECT seq, kind, payload, created_at_iso, prev_hash, row_hash"
                " FROM audit.audit_hash_chain ORDER BY seq"
            )
            for seq, kind, payload, created_at_iso, prev_hash, row_hash in cursor:
                expected_seq += 1
                digest = hashlib.sha256(
                    previous.encode() + payload + created_at_iso.encode()
                ).hexdigest()
                if (seq, prev_hash, row_hash) != (expected_seq, previous, digest):
                    return False
                if not _is_canonical_event(kind, payload):
                    return False
                previous = row_hash
        return True


def _is_canonical_event(kind: str, payload: bytes) -> bool:
    """Canonical JSON of an object whose ``t`` names the row's kind."""
    try:
        event = json.loads(payload, parse_float=Decimal)
        return (
            isinstance(event, dict)
            and str(event.get("t")).startswith(f"lp/audit/{kind}/")
            and canonical_bytes(event) == payload
        )
    except (ValueError, TypeError, RecursionError):
        return False
