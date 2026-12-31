"""The capture steps of a run, each idempotent: pin, extract, land, decode, prove (F3, F5, F7).

A step reads what earlier steps persisted, does its work, and persists the result with its
audit event in one transaction; run it again and it finds its work done and returns the same
answer. Task 11 makes each step a Temporal activity. Dependencies come in through ``Capture``,
so a test or a workflow chooses the source, the stores, the KMS and the record core.

States move forward only through the database's legal transitions (``RunState``). A lost cut
abandons the run: its rows can never meet rows of another cut, because the cut is part of the
batch key and so of every object name, salt and commitment.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final, TypeVar

import pyarrow as pa
from pydantic import TypeAdapter, ValidationError

from ledgerproof.core.canonical import CanonicalValue, canonical_bytes
from ledgerproof.core.clock import Clock
from ledgerproof.ingestion.capture.chunks import (
    CaptureSettings,
    check_chunk,
    check_missing,
    check_rejects,
    chunk_key,
    commitments,
    event_key,
    frame_records,
    from_parquet,
    to_parquet,
    typed_table,
)
from ledgerproof.ingestion.capture.totals import Total, captured_totals, judge
from ledgerproof.ingestion.connector.base import (
    CloseScope,
    ControlTotal,
    Cut,
    RawChunk,
    SourceConnector,
)
from ledgerproof.ingestion.contract.model import SourceContract
from ledgerproof.ingestion.decode.protocol import DecodeResult, RecordCore
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.proof.commit import BatchScope, batch_key, batch_salt_message
from ledgerproof.ingestion.proof.manifest import TotalFact
from ledgerproof.ingestion.proof.merkle import leaf_hash, tree_head
from ledgerproof.ingestion.states import Completeness, RunState
from ledgerproof.ingestion.store.capture_store import (
    AuditEvent,
    BatchEnd,
    BatchRecord,
    CaptureStore,
    DecodedRecord,
    LandedRecord,
    ProofRecord,
    Quarantine,
    RunSpec,
)
from ledgerproof.ingestion.store.crypto import chunk_aad, open_chunk, seal_chunk
from ledgerproof.ingestion.store.kms import Kms
from ledgerproof.ingestion.store.metadata import RunKey
from ledgerproof.ingestion.store.objects import (
    ObjectStore,
    PutOutcome,
    land_chunk,
    new_wrapped_data_key,
    typed_object_key,
)
from ledgerproof.ingestion.types import ObjectName

__all__ = [
    "Capture",
    "Progress",
    "RunSpec",
    "batch_scope",
    "capture_run",
    "decode_chunk",
    "extract_next",
    "finish_extract",
    "mark_decoded",
    "open_run",
    "pin",
    "prove",
    "release_cut",
    "signable_totals",
]

DECODER: Final = "python-reference/1"
_RETRIED: Final = frozenset({ReasonCode.DECODER_TIMEOUT, ReasonCode.DECODER_CRASHED})
_QUARANTINED: Final = _RETRIED | {ReasonCode.DECODER_OVERSIZE, ReasonCode.DECODER_PROTOCOL}
_HASH: Final = 32
_ORDER: Final = (
    RunState.DETECTED,
    RunState.PINNED,
    RunState.EXTRACTING,
    RunState.LANDED,
    RunState.DECODED,
    RunState.PROVED,
    RunState.HELD,
    RunState.SEALED,
    RunState.PUBLISHED,
)
_WORST_FIRST: Final = (Completeness.INCOMPLETE, Completeness.UNPROVABLE, Completeness.COMPLETE)
_TOTALS: Final = TypeAdapter(tuple[TotalFact, ...])
_T = TypeVar("_T")


@dataclass
class Capture:
    """What every step needs. ``source_id`` names the configured ``source``: a run for any
    other is refused, because the manifest signs it. ``sleep`` takes whole seconds; tests pass
    a no-op.
    """

    store: CaptureStore
    objects: ObjectStore
    kms: Kms
    source_id: str
    source: SourceConnector
    core: RecordCore
    contracts: Mapping[str, SourceContract]
    settings: CaptureSettings
    clock: Clock
    decoder: str = DECODER
    sleep: Callable[[int], None] = time.sleep
    _keys: dict[bytes, bytes] = field(default_factory=dict, repr=False)  # unwrapped, per batch

    def data_key(self, batch: BatchRecord) -> bytes:
        """The batch's data key, unwrapped once per batch for this process."""
        if batch.batch_key not in self._keys:
            self._keys[batch.batch_key] = self.kms.unwrap_key(batch.wrapped_dek)
        return self._keys[batch.batch_key]


@dataclass(frozen=True, slots=True)
class Progress:
    done: bool
    chunks: int
    records: int


# ---------------------------------------------------------------- shared rules


def _deadline(capture: Capture, deadline: datetime) -> None:
    if capture.clock.now() > deadline:
        raise IngestError(ReasonCode.STEP_DEADLINE)


def _state(capture: Capture, run: RunKey) -> tuple[int, RunState]:
    seq, state = capture.store.latest_state(run)
    if state in (RunState.ABANDONED, RunState.FAILED):
        raise IngestError(ReasonCode.RUN_STATE_REFUSED, run_id=run.run_id, state=state.value)
    return seq, state


def _at_least(state: RunState, wanted: RunState) -> bool:
    return _ORDER.index(state) >= _ORDER.index(wanted)


def _require(capture: Capture, run: RunKey, earliest: RunState) -> RunState:
    _, state = _state(capture, run)
    if not _at_least(state, earliest):
        raise IngestError(ReasonCode.RUN_STATE_REFUSED, run_id=run.run_id, state=state.value)
    return state


def _advance(capture: Capture, run: RunKey, to: RunState) -> None:
    """Record ``to`` unless it is already the run's state. The database judges the move."""
    seq, state = capture.store.latest_state(run)
    if state is to:
        return
    try:
        capture.store.append_event(run, seq + 1, to, valid_from=capture.clock.now())
    except IngestError as error:
        if error.code is not ReasonCode.SEQUENCE_TAKEN:
            raise
        if capture.store.latest_state(run)[1] is not to:  # another writer moved it elsewhere
            raise


def _abandon(capture: Capture, run: RunKey) -> None:
    _advance(capture, run, RunState.ABANDONED)


def batch_scope(capture: Capture, run: RunKey, obj: str, cut: Cut) -> BatchScope:
    """What a batch of the run reads: its key, salts, object names and data key follow."""
    spec = capture.store.run_spec(run)
    return BatchScope(
        tenant=capture.store.tenant,
        entity=run.legal_entity,
        source=spec.source_id,
        ledger=spec.ledger,
        object=obj,
        period=spec.period,
        close_epoch=spec.close_epoch,
        cut_kind=cut.kind,
        cut_value=cut.value,
    )


def _cut(capture: Capture, run: RunKey) -> Cut:
    cut = capture.store.cut(run)
    if cut is None:
        raise IngestError(ReasonCode.CAPTURE_INCONSISTENT, run_id=run.run_id)
    return cut


def _batch(capture: Capture, run: RunKey, obj: str) -> tuple[BatchRecord, SourceContract]:
    contract = capture.contracts.get(obj)
    found = [b for b in capture.store.batches(run) if b.object_name == obj]
    if contract is None or not found:
        raise IngestError(ReasonCode.SOURCE_REQUEST_INVALID, object=obj)
    if (found[0].contract_version, found[0].schema_fingerprint) != (
        contract.version,
        contract.fingerprint,
    ):
        raise IngestError(ReasonCode.CAPTURE_INCONSISTENT, object=obj)
    return found[0], contract


def _key_aad(batch: bytes, seq: int) -> bytes:
    return canonical_bytes({"t": "lp/l01/last-key-aad/1", "batch_key": batch.hex(), "seq": seq})


def _retain_until(capture: Capture) -> datetime:
    return capture.clock.now() + timedelta(days=capture.settings.retention_days)


def _with_source(capture: Capture, run: RunKey, call: Callable[[], _T]) -> _T:  # noqa: UP047
    """A source call at the run's cut. A lost cut abandons the run, then raises."""
    try:
        return call()
    except IngestError as error:
        if error.code is ReasonCode.CUT_LOST:
            _abandon(capture, run)
        raise


def release_cut(capture: Capture, cut: Cut) -> bool:
    """End the cut if the source can be told to. A failure is never the run's: its records are
    landed or it has ended, and a cut nobody released ends with its keeper's lifetime.
    """
    try:
        capture.source.release_cut(cut)
    except IngestError:
        return False
    return True


# ---------------------------------------------------------------- the steps


def _same_source(capture: Capture, spec: RunSpec) -> None:
    if spec.source_id != capture.source_id:
        raise IngestError(ReasonCode.SOURCE_REQUEST_INVALID, source=spec.source_id)


def open_run(capture: Capture, spec: RunSpec) -> RunKey:
    """Record the close and the run, ``DETECTED``. Phase 2 calls this from a close signal."""
    _same_source(capture, spec)
    return capture.store.open_run(spec)


def _confirm_close(capture: Capture, run: RunKey, cut: Cut) -> dict[str, CanonicalValue]:
    """The source, asked at the cut, must say this very close is closed at the run's epoch.

    A batch is a whole source object, so nothing else ties its rows to the close the manifest
    signs: without this a mistyped, open or unknown period would seal as complete. The
    completeness verdict then covers the close's own figures, zero if it holds no line.
    """
    spec = capture.store.run_spec(run)
    scope = CloseScope(legal_entity=run.legal_entity, ledger=spec.ledger, period=spec.period)
    said = _with_source(capture, run, lambda: capture.source.close_status(scope, cut))
    if (said.status, said.close_epoch) != ("CLOSED", spec.close_epoch):
        raise IngestError(
            ReasonCode.CLOSE_NOT_CONFIRMED,
            run_id=run.run_id,
            status=said.status,
            stated_epoch=str(said.close_epoch),
        )
    return {**scope.model_dump(), "close_epoch": spec.close_epoch, "status": said.status}


def pin(capture: Capture, run: RunKey, *, deadline: datetime) -> Cut:
    """Take the run's one cut, confirm the close at it, and make each object's batch key and
    wrapped data key.

    All are persisted before the run is ``PINNED``, so a retry acquires no second cut and
    lands every chunk under the same key. A run already pinned was confirmed then; its cut may
    be gone since, so the source is not asked again.
    """
    _deadline(capture, deadline)
    _, state = _state(capture, run)
    if _at_least(state, RunState.PINNED):
        return _cut(capture, run)
    _same_source(capture, capture.store.run_spec(run))
    cut = capture.store.cut(run)
    if cut is None:
        acquired = capture.source.acquire_cut()
        try:
            cut = capture.store.record_cut(run, acquired, valid_from=capture.clock.now())
        except BaseException:  # nobody could find it again to release it
            release_cut(capture, acquired)
            raise
        if cut != acquired:  # another attempt kept its cut first
            release_cut(capture, acquired)
    close = _confirm_close(capture, run, cut)
    capabilities = capture.source.capabilities()
    capture.store.record_software(
        run,
        connector=f"{capabilities.connector}/{capabilities.version}",
        record_core=capture.decoder,
        valid_from=capture.clock.now(),
    )
    offered = capabilities.totals_objects
    batches: list[CanonicalValue] = []
    for obj in sorted(capture.contracts):
        contract = capture.contracts[obj]
        record = BatchRecord(
            object_name=obj,
            batch_key=batch_key(batch_scope(capture, run, obj, cut)),
            contract_version=contract.version,
            schema_fingerprint=contract.fingerprint,
            wrapped_dek=new_wrapped_data_key(capture.kms),
            kms_key_id=capture.kms.key_id,
            kms_key_class=capture.kms.key_class,
            totals_offered=ObjectName(obj) in offered,
        )
        kept = capture.store.record_batch(run, record, valid_from=capture.clock.now())
        batches.append({"object": obj, "batch_key": kept.batch_key.hex()})
    payload: dict[str, CanonicalValue] = {
        "t": "lp/audit/pin/1",
        "run": run.run_id,
        "cut": {"kind": cut.kind, "value": cut.value, "strength": cut.strength.value},
        "close": close,
        "batches": batches,
    }
    capture.store.append_audit("pin", payload, event_key=event_key(run.run_id, "pin"))
    _advance_to(capture, run, RunState.PINNED)
    return cut


def _advance_to(capture: Capture, run: RunKey, to: RunState) -> None:
    """Move forward to ``to`` unless the run is already there or past it."""
    _, state = _state(capture, run)
    if not _at_least(state, to):
        _advance(capture, run, to)


def extract_next(capture: Capture, run: RunKey, obj: str, *, deadline: datetime) -> Progress:
    """Land the object's next chunk at the run's cut, or end its batch with the source's totals.

    The next chunk starts after the last recorded one, so a step killed anywhere resumes
    without loss: a chunk landed but not recorded is landed again, found equal, and recorded.
    """
    _deadline(capture, deadline)
    state = _require(capture, run, RunState.PINNED)
    batch, contract = _batch(capture, run, obj)
    end = capture.store.batch_end(run, batch.batch_key)
    if end is not None:
        return Progress(done=True, chunks=end.chunk_count, records=end.record_count)
    if _at_least(state, RunState.LANDED):  # landed without this batch's end: never legal
        raise IngestError(ReasonCode.CAPTURE_INCONSISTENT, object=obj)
    _advance_to(capture, run, RunState.EXTRACTING)
    cut = _cut(capture, run)
    landed = capture.store.landed(run, batch.batch_key)
    seq = len(landed)
    first = sum(chunk.record_count for chunk in landed)
    after = None
    if landed:
        last = landed[-1]
        after = open_chunk(
            last.last_key_sealed, capture.data_key(batch), _key_aad(batch.batch_key, last.seq)
        )

    def read() -> RawChunk:
        limit = capture.settings.max_records_per_chunk
        room = capture.settings.max_chunk_bytes
        return capture.source.read_chunk(ObjectName(obj), cut, after, limit, max_bytes=room)

    chunk = _with_source(capture, run, read)
    spans = check_chunk(chunk, contract, capture.settings)
    if not spans:
        return _end_batch(capture, run, obj=obj, batch=batch, cut=cut, chunks=seq, records=first)

    scope = batch_scope(capture, run, obj, cut)
    raw = chunk.data
    stored = land_chunk(
        capture.objects,
        capture.kms,
        scope,
        seq,
        raw,
        wrapped_dek=batch.wrapped_dek,
        retain_until=_retain_until(capture),
    )
    dek = capture.data_key(batch)
    record = LandedRecord(
        batch_key=batch.batch_key,
        seq=seq,
        chunk_key=chunk_key(batch.batch_key, seq),
        first_pos=first,
        record_count=len(spans),
        byte_count=len(raw),
        content_sha256=stored.sha256,
        last_key_sealed=seal_chunk(spans[-1].native_key, dek, _key_aad(batch.batch_key, seq)),
        object_key=stored.key,
        version_id=stored.version_id,
        ciphertext_length=stored.ciphertext_length,
    )
    payload: dict[str, CanonicalValue] = {
        "t": "lp/audit/chunk/1",
        "run": run.run_id,
        "object": obj,
        "batch_key": batch.batch_key.hex(),
        "seq": seq,
        "first_pos": first,
        "records": len(spans),
        "bytes": len(raw),
        "content_sha256": stored.sha256,
        "version_id": stored.version_id,
    }
    capture.store.record_landed(
        run,
        record,
        valid_from=capture.clock.now(),
        audit=AuditEvent("chunk", payload, event_key(run.run_id, "land", obj, seq)),
    )
    return Progress(done=False, chunks=seq + 1, records=first + len(spans))


def signable_totals(body: bytes, obj: str) -> tuple[TotalFact, ...]:
    """The stated figures as the manifest signs them. One it cannot hold is refused here, when
    it is read: at the seal, the whole capture would already have been done for nothing.
    """
    try:
        return _TOTALS.validate_json(body)
    except ValidationError:  # its text quotes the source's figure
        raise IngestError(ReasonCode.TOTAL_NOT_SIGNABLE, object=obj) from None


def _end_batch(
    capture: Capture,
    run: RunKey,
    *,
    obj: str,
    batch: BatchRecord,
    cut: Cut,
    chunks: int,
    records: int,
) -> Progress:
    """The source's own figures, read at the same cut, close the batch."""

    def totals() -> tuple[ControlTotal, ...]:
        return capture.source.control_totals(ObjectName(obj), cut)

    stated = _with_source(capture, run, totals)
    body = canonical_bytes([total.model_dump(mode="json") for total in stated])
    signable_totals(body, obj)
    payload: dict[str, CanonicalValue] = {
        "t": "lp/audit/batch-end/1",
        "run": run.run_id,
        "object": obj,
        "batch_key": batch.batch_key.hex(),
        "chunks": chunks,
        "records": records,
        "control_totals_sha256": hashlib.sha256(body).hexdigest(),
    }
    capture.store.record_batch_end(
        run,
        BatchEnd(batch.batch_key, chunks, records, body),
        valid_from=capture.clock.now(),
        audit=AuditEvent("batch-end", payload, event_key(run.run_id, "batch-end", obj)),
    )
    return Progress(done=True, chunks=chunks, records=records)


def finish_extract(capture: Capture, run: RunKey, *, deadline: datetime) -> bool:
    """``LANDED`` once every batch has ended. False before that. The cut is released first, if
    the source can be reached: every record is landed, so an outage now must not fail the run.
    """
    _deadline(capture, deadline)
    _, state = _state(capture, run)
    if _at_least(state, RunState.LANDED):
        return True
    batches = capture.store.batches(run)
    if not batches or any(capture.store.batch_end(run, b.batch_key) is None for b in batches):
        return False
    release_cut(capture, _cut(capture, run))
    _advance(capture, run, RunState.LANDED)
    return True


def decode_chunk(
    capture: Capture, run: RunKey, obj: str, seq: int, *, deadline: datetime
) -> DecodedRecord:
    """Commit every record of one landed chunk, decode it, and land its typed form.

    The commitments come from the parent's own framing, so even a chunk the decoder cannot
    handle is committed; it is then quarantined with its reason code, never skipped.
    """
    _deadline(capture, deadline)
    _require(capture, run, RunState.LANDED)
    batch, contract = _batch(capture, run, obj)
    done = [d for d in capture.store.decoded(run, batch.batch_key) if d.seq == seq]
    if done:
        return done[0]
    found = [c for c in capture.store.landed(run, batch.batch_key) if c.seq == seq]
    if not found:
        raise IngestError(ReasonCode.CHUNK_POSITION_INVALID, object=obj, seq=str(seq))
    landed = found[0]
    dek = capture.data_key(batch)
    sealed = capture.objects.get(landed.object_key, landed.version_id)
    plain = open_chunk(sealed, dek, chunk_aad(landed.object_key, batch.batch_key, seq))
    records = frame_records(plain, contract)
    spans = [span for span, _ in records]
    if (
        hashlib.sha256(plain).hexdigest() != landed.content_sha256
        or len(spans) != landed.record_count
    ):
        raise IngestError(ReasonCode.CAPTURE_INCONSISTENT, object=obj, seq=str(seq))
    k_batch = capture.kms.mac(batch_salt_message(batch.batch_key))
    entries = capture.core.commit(plain, spans, k_batch, landed.first_pos, contract.fingerprint)
    leaves = b"".join(leaf_hash(entry) for entry in entries)

    try:
        result = _decode(capture, plain, contract, deadline)
        check_rejects(records, result, contract)
        check_missing(result.rows, contract)
        typed = typed_table(result.rows, spans, landed.first_pos, seq, commitments(entries))
    except IngestError as error:
        if error.code not in _QUARANTINED:
            raise
        decoded = DecodedRecord(
            batch_key=batch.batch_key,
            seq=seq,
            outcome="QUARANTINED",
            reason_code=error.code.value,
            record_count=len(spans),
            row_count=0,
            reject_count=0,
            rejects=canonical_bytes([]),
            leaf_hashes=leaves,
            typed_key=None,
            typed_version=None,
            captured_totals=canonical_bytes([]),
            decoder=capture.decoder,
        )
        hold = Quarantine(error.code.value, landed.object_key, contract.version)
        return _record_decoded(capture, run, obj, decoded, hold)

    totals = captured_totals(result.rows, contract)
    scope = batch_scope(capture, run, obj, _cut(capture, run))
    key = typed_object_key(scope, seq)
    version = _land_typed(capture, key, typed=typed, dek=dek, batch=batch.batch_key, seq=seq)
    rejects = [
        {"pos": landed.first_pos + r.index, "code": r.code.value, "field": r.field}
        for r in result.rejects
    ]
    decoded = DecodedRecord(
        batch_key=batch.batch_key,
        seq=seq,
        outcome="DECODED",
        reason_code=None,
        record_count=len(spans),
        row_count=result.rows.num_rows,
        reject_count=len(result.rejects),
        rejects=canonical_bytes(rejects),
        leaf_hashes=leaves,
        typed_key=key,
        typed_version=version,
        captured_totals=_totals_json(totals),
        decoder=capture.decoder,
    )
    return _record_decoded(capture, run, obj, decoded, None)


def _decode(
    capture: Capture, plain: bytes, contract: SourceContract, deadline: datetime
) -> DecodeResult:
    """Up to ``decode_attempts`` tries for a timeout or a crash, with doubling backoff."""
    failed = 0
    while True:
        try:
            return capture.core.decode(plain, contract)
        except IngestError as error:
            failed += 1
            if error.code not in _RETRIED or failed >= capture.settings.decode_attempts:
                raise
        _deadline(capture, deadline)
        capture.sleep(capture.settings.decode_backoff_s * 2 ** (failed - 1))


def _land_typed(
    capture: Capture, key: str, *, typed: pa.Table, dek: bytes, batch: bytes, seq: int
) -> str:
    """Seal and store the typed Parquet once. A copy already there must hold the same rows."""
    aad = chunk_aad(key, batch, seq)
    data = to_parquet(typed)
    stored = capture.objects.put_once(key, seal_chunk(data, dek, aad), _retain_until(capture))
    if stored.outcome is PutOutcome.EXISTS:
        earlier = from_parquet(open_chunk(capture.objects.get(key, stored.version_id), dek, aad))
        if not earlier.equals(typed):
            raise IngestError(ReasonCode.CAPTURE_INCONSISTENT, seq=str(seq))
    return stored.version_id


def _totals_json(totals: Sequence[Total]) -> bytes:
    return canonical_bytes(
        [
            {
                "total_name": t.total_name,
                "legal_entity": t.legal_entity,
                "ledger": t.ledger,
                "period": t.period,
                "currency": t.currency,
                "unscaled": str(t.unscaled),
                "scale": t.scale,
            }
            for t in totals
        ]
    )


def _record_decoded(
    capture: Capture, run: RunKey, obj: str, decoded: DecodedRecord, hold: Quarantine | None
) -> DecodedRecord:
    payload: dict[str, CanonicalValue] = {
        "t": "lp/audit/decode/1",
        "run": run.run_id,
        "object": obj,
        "batch_key": decoded.batch_key.hex(),
        "seq": decoded.seq,
        "outcome": decoded.outcome,
        "reason_code": decoded.reason_code,
        "records": decoded.record_count,
        "rows": decoded.row_count,
        "rejects": decoded.reject_count,
        "leaf_hashes_sha256": hashlib.sha256(decoded.leaf_hashes).hexdigest(),
        "typed_version": decoded.typed_version,
        "decoder": decoded.decoder,
    }
    return capture.store.record_decoded(
        run,
        decoded,
        valid_from=capture.clock.now(),
        audit=AuditEvent("decode", payload, event_key(run.run_id, "decode", obj, decoded.seq)),
        quarantine=hold,
    )


def mark_decoded(capture: Capture, run: RunKey, *, deadline: datetime) -> bool:
    """``DECODED`` once every landed chunk of every batch is decoded. False before that."""
    _deadline(capture, deadline)
    _, state = _state(capture, run)
    if _at_least(state, RunState.DECODED):
        return True
    if state is not RunState.LANDED:
        return False
    for batch in capture.store.batches(run):
        end = capture.store.batch_end(run, batch.batch_key)
        decoded = capture.store.decoded(run, batch.batch_key)
        if end is None or len(decoded) != end.chunk_count:
            return False
    _advance(capture, run, RunState.DECODED)
    return True


def prove(capture: Capture, run: RunKey, *, deadline: datetime) -> Completeness:
    """Rebuild each batch's count and root from its leaf hashes and judge it against the
    source's own figures. ``PROVED``, then ``HELD`` if any batch is not complete.
    """
    _deadline(capture, deadline)
    state = _require(capture, run, RunState.DECODED)
    verdicts: list[Completeness] = []
    for batch in capture.store.batches(run):
        kept = capture.store.proof(run, batch.batch_key)
        verdicts.append(kept.verdict if kept is not None else _prove_batch(capture, run, batch))
    overall = min(verdicts, key=_WORST_FIRST.index, default=Completeness.UNPROVABLE)
    if state is RunState.DECODED:
        _advance(capture, run, RunState.PROVED)
    if overall is not Completeness.COMPLETE:
        _advance_to(capture, run, RunState.HELD)
    return overall


def _prove_batch(capture: Capture, run: RunKey, batch: BatchRecord) -> Completeness:
    end = capture.store.batch_end(run, batch.batch_key)
    decoded = capture.store.decoded(run, batch.batch_key)
    if end is None or [d.seq for d in decoded] != list(range(end.chunk_count)):
        raise IngestError(ReasonCode.CAPTURE_INCONSISTENT, object=batch.object_name)
    leaves = b"".join(d.leaf_hashes for d in decoded)
    count = len(leaves) // _HASH
    if count != end.record_count:
        raise IngestError(ReasonCode.CAPTURE_INCONSISTENT, object=batch.object_name)
    root = tree_head(leaves[i : i + _HASH] for i in range(0, len(leaves), _HASH))
    expected = [
        ControlTotal.model_validate(item)
        for item in json.loads(end.control_totals, parse_float=Decimal)
    ]
    captured = [
        Total(**{**item, "unscaled": int(item["unscaled"])})
        for d in decoded
        for item in json.loads(d.captured_totals, parse_float=Decimal)
    ]
    rejected = sum(d.reject_count for d in decoded)
    quarantined = sum(1 for d in decoded if d.outcome == "QUARANTINED")
    verdict = judge(
        batch.object_name,
        expected,
        captured,
        records=count,
        rejected=rejected,
        quarantined=quarantined,
        totals_offered=batch.totals_offered,
    )
    body = canonical_bytes(verdict.to_canonical())
    payload: dict[str, CanonicalValue] = {
        "t": "lp/audit/proof/1",
        "run": run.run_id,
        "object": batch.object_name,
        "batch_key": batch.batch_key.hex(),
        "records": count,
        "merkle_root": root.hex(),
        "verdict": verdict.to_canonical(),
    }
    capture.store.record_proof(
        run,
        ProofRecord(
            batch_key=batch.batch_key,
            record_count=count,
            merkle_root=root,
            verdict=verdict.status,
            reason=verdict.reason.value,
            grade=verdict.grade,
            rejected=rejected,
            quarantined=quarantined,
            verdict_json=body,
        ),
        valid_from=capture.clock.now(),
        audit=AuditEvent("proof", payload, event_key(run.run_id, "proof", batch.object_name)),
    )
    return verdict.status


def capture_run(capture: Capture, run: RunKey, *, deadline: datetime) -> Completeness:
    """Every step in order, each once more if it finds its work already done. For tests and
    the Phase 1 slice; the workflow (Task 11) runs the same steps as separate activities.
    """
    pin(capture, run, deadline=deadline)
    for obj in sorted(capture.contracts):
        while not extract_next(capture, run, obj, deadline=deadline).done:
            pass
    if not finish_extract(capture, run, deadline=deadline):
        raise IngestError(ReasonCode.CAPTURE_INCONSISTENT, run_id=run.run_id)
    for batch in capture.store.batches(run):
        for chunk in capture.store.landed(run, batch.batch_key):
            decode_chunk(capture, run, batch.object_name, chunk.seq, deadline=deadline)
    if not mark_decoded(capture, run, deadline=deadline):
        raise IngestError(ReasonCode.CAPTURE_INCONSISTENT, run_id=run.run_id)
    return prove(capture, run, deadline=deadline)
