"""Seal a proved run: one signed manifest, chained to its source's last one (F6, Task 10).

Phase 1 seals only a run whose every batch is ``COMPLETE``. Before signing, the seal reads every
stored object back, opens each chunk and checks it against its recorded digest, and writes each
batch's capture log: the stored objects with the digest and length of their bytes. Then:

1. the signed manifest is stored under its own hash, so a crash after it leaves only an
   unreferenced object, never a sealed row without its manifest;
2. one transaction writes the snapshot row, where its manifest is, each batch's capture log,
   the audit entry and the ``SEALED`` event. It is refused (``SEAL_CONFLICT``) if another seal
   extended the source's chain since this one read it; the retried step then reads it again.

A seal that already happened is returned as it was stored. ``export_bundle`` and
``export_landing`` write what an auditor's ``lpi-verify`` reads.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Final

import pyarrow as pa
from pydantic import TypeAdapter

from ledgerproof.core.canonical import CanonicalValue, canonical_bytes, canonical_datetime_str
from ledgerproof.ingestion.capture.chunks import (
    commitments,
    event_key,
    frame_records,
    from_parquet,
    typed_table,
)
from ledgerproof.ingestion.capture.pipeline import Capture, batch_scope
from ledgerproof.ingestion.connector.base import Cut
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.proof.bundle import BundleRecord, ProofBundle
from ledgerproof.ingestion.proof.commit import batch_salt_message, record_salt
from ledgerproof.ingestion.proof.errors import VerificationError
from ledgerproof.ingestion.proof.landing import CaptureLog, LogObject, capture_log_bytes
from ledgerproof.ingestion.proof.manifest import (
    BatchFact,
    CaptureWindow,
    CutFact,
    Identity,
    Manifest,
    SignedManifest,
    SigningKey,
    Software,
    TotalFact,
    TypedFact,
    manifest_sha256,
    read_signed,
    signed_bytes,
    signing_message,
)
from ledgerproof.ingestion.proof.merkle import inclusion_path
from ledgerproof.ingestion.states import Completeness, RunState
from ledgerproof.ingestion.store.capture_store import (
    AuditEvent,
    BatchRecord,
    BatchSeal,
    ProofRecord,
    SealRecord,
    SnapshotRef,
)
from ledgerproof.ingestion.store.crypto import chunk_aad, open_chunk
from ledgerproof.ingestion.store.metadata import RunKey
from ledgerproof.ingestion.store.objects import PutOutcome, capture_log_key, manifest_object_key

__all__ = [
    "SealedSnapshot",
    "export_bundle",
    "export_landing",
    "logical_sha256",
    "rebuild_typed",
    "seal",
]

_HASH: Final = 32
_TOTALS: Final = TypeAdapter(tuple[TotalFact, ...])


@dataclass(frozen=True)
class SealedSnapshot:
    run: RunKey
    signed: SignedManifest
    manifest_sha256: str
    object_key: str
    version_id: str

    @property
    def manifest(self) -> Manifest:
        return self.signed.manifest


def _inconsistent(**ids: str) -> IngestError:
    return IngestError(ReasonCode.CAPTURE_INCONSISTENT, **ids)


def _retain_until(capture: Capture) -> datetime:
    return capture.clock.now() + timedelta(days=capture.settings.retention_days)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- the logical digest (AT-15)


def _text(value: object) -> CanonicalValue:
    """One typed value as text; the column types are hashed once, ahead of the rows."""
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _logical_type(kind: pa.DataType) -> str:
    """A type's name without the child field name of a list, which Parquet renames."""
    if pa.types.is_list(kind) or pa.types.is_large_list(kind):
        return f"list<{_logical_type(kind.value_type)}>"
    return str(kind)


def logical_sha256(tables: Sequence[pa.Table]) -> str:
    """The digest of the typed rows, in position order, not of the Parquet bytes that hold
    them: the same rows written twice may differ byte for byte. No table gives SHA256("").
    """
    digest = hashlib.sha256()
    if tables:
        table = pa.concat_tables(tables).sort_by("_lp_pos")
        header = [[f.name, _logical_type(f.type)] for f in table.schema]
        digest.update(canonical_bytes(header) + b"\n")
        for row in table.to_pylist():
            digest.update(canonical_bytes({k: _text(v) for k, v in row.items()}) + b"\n")
    return digest.hexdigest()


# ---------------------------------------------------------------- sealing


def seal(
    capture: Capture, run: RunKey, *, identity: Identity, deadline: datetime
) -> SealedSnapshot:
    """Sign and record the run's snapshot. Refuses a run that is not ``PROVED`` and complete."""
    if capture.clock.now() > deadline:
        raise IngestError(ReasonCode.STEP_DEADLINE)
    seq, state = capture.store.latest_state(run)
    kept = capture.store.snapshot_of(run)
    if kept is not None:
        return _load(capture, run, kept)
    if state is not RunState.PROVED:
        code = ReasonCode.SEAL_REFUSED if state is RunState.HELD else ReasonCode.RUN_STATE_REFUSED
        raise IngestError(code, run_id=run.run_id, state=state.value)
    batches = capture.store.batches(run)
    proofs = [capture.store.proof(run, b.batch_key) for b in batches]
    complete = [p for p in proofs if p is not None and p.verdict is Completeness.COMPLETE]
    if not batches or len(complete) != len(batches):
        raise IngestError(ReasonCode.SEAL_REFUSED, run_id=run.run_id)

    spec = capture.store.run_spec(run)
    cut = capture.store.cut(run)
    software = capture.store.software(run)
    if cut is None or software is None:
        raise _inconsistent(run_id=run.run_id)
    connector, record_core = software
    start, end = capture.store.capture_window(run)
    sealed = [
        _seal_batch(capture, run, batch=b, proof=p, cut=cut, record_core=record_core)
        for b, p in zip(batches, complete, strict=True)
    ]
    head = capture.store.chain_head(run.legal_entity, spec.source_id)
    latest = capture.store.latest_version(spec)
    manifest = Manifest(
        tenant_id=capture.store.tenant,
        legal_entity=run.legal_entity,
        source_id=spec.source_id,
        ledger=spec.ledger,
        period=spec.period,
        close_epoch=spec.close_epoch,
        snapshot_version=(latest or 0) + 1,
        supersedes=latest,
        prev_manifest_sha256=head,
        cut=CutFact(kind=cut.kind, value=cut.value, strength=cut.strength.value),
        status=Completeness.COMPLETE.value,
        acting_identity=identity,
        capture=CaptureWindow(start=canonical_datetime_str(start), end=canonical_datetime_str(end)),
        software=Software(connector=connector, decoder=record_core, record_core=record_core),
        batches=tuple(fact for fact, _ in sealed),
        release=None,
        signing_key=SigningKey(id=capture.kms.key_id, key_class=capture.kms.key_class),
    )
    digest = manifest_sha256(manifest)
    signed = SignedManifest(
        t="lp/l01/signed-manifest/1",
        manifest=manifest,
        signature=capture.kms.sign(signing_message(manifest)).hex(),
        public_key=capture.kms.public_key().hex(),
    )
    key = manifest_object_key(capture.store.tenant, run.legal_entity, spec.source_id, digest)
    stored = capture.objects.put_once(key, signed_bytes(signed), _retain_until(capture))
    if stored.outcome is PutOutcome.EXISTS:  # an earlier attempt signed the same manifest
        signed = _read_signed(capture.objects.get(key, stored.version_id))
        if signed.manifest != manifest:
            raise _inconsistent(run_id=run.run_id)

    payload: dict[str, CanonicalValue] = {
        "t": "lp/audit/seal/1",
        "run": run.run_id,
        "manifest_sha256": digest,
        "snapshot_version": manifest.snapshot_version,
        "prev_manifest_sha256": head,
        "signing_key_id": capture.kms.key_id,
        "batches": [
            {
                "object": f.object,
                "batch_key": f.batch_key,
                "capture_log_sha256": f.capture_log_sha256,
            }
            for f, _ in sealed
        ],
    }
    capture.store.record_seal(
        run,
        SealRecord(
            spec=spec,
            snapshot_version=manifest.snapshot_version,
            supersedes=latest,
            manifest_sha256=digest,
            prev_manifest_sha256=head,
            object_key=key,
            version_id=stored.version_id,
            batches=tuple(s for _, s in sealed),
        ),
        seq=seq + 1,
        valid_from=capture.clock.now(),
        audit=AuditEvent("seal", payload, event_key(run.run_id, "seal")),
    )
    return SealedSnapshot(run, signed, digest, key, stored.version_id)


def _read_signed(data: bytes) -> SignedManifest:
    try:
        return read_signed(data)
    except VerificationError:
        raise _inconsistent() from None


def _load(capture: Capture, run: RunKey, kept: SnapshotRef) -> SealedSnapshot:
    signed = _read_signed(capture.objects.get(kept.object_key, kept.version_id))
    if manifest_sha256(signed.manifest) != kept.manifest_sha256:
        raise _inconsistent(run_id=run.run_id)
    return SealedSnapshot(run, signed, kept.manifest_sha256, kept.object_key, kept.version_id)


def _listed(role: str, seq: int, key: str, version_id: str, data: bytes) -> LogObject:
    return LogObject.model_validate(
        {
            "role": role,
            "seq": seq,
            "key": key,
            "version_id": version_id,
            "sha256": _sha256(data),
            "length": len(data),
        }
    )


def _seal_batch(
    capture: Capture,
    run: RunKey,
    *,
    batch: BatchRecord,
    proof: ProofRecord,
    cut: Cut,
    record_core: str,
) -> tuple[BatchFact, BatchSeal]:
    """Read back every object of the batch, check the chunks, and store its capture log."""
    named = {"object": batch.object_name}
    end = capture.store.batch_end(run, batch.batch_key)
    if end is None:
        raise _inconsistent(**named)
    dek = capture.data_key(batch)
    listed: list[LogObject] = []
    for chunk in capture.store.landed(run, batch.batch_key):
        stored = capture.objects.get(chunk.object_key, chunk.version_id)
        plain = open_chunk(stored, dek, chunk_aad(chunk.object_key, batch.batch_key, chunk.seq))
        if _sha256(plain) != chunk.content_sha256:
            raise _inconsistent(**named)
        listed.append(_listed("chunk", chunk.seq, chunk.object_key, chunk.version_id, stored))
    tables: list[pa.Table] = []
    decoded = capture.store.decoded(run, batch.batch_key)
    for d in decoded:
        if d.typed_key is None or d.typed_version is None:
            raise _inconsistent(**named)
        stored = capture.objects.get(d.typed_key, d.typed_version)
        tables.append(
            from_parquet(open_chunk(stored, dek, chunk_aad(d.typed_key, batch.batch_key, d.seq)))
        )
        listed.append(_listed("typed", d.seq, d.typed_key, d.typed_version, stored))
    decoders = {d.decoder for d in decoded} or {record_core}
    if len(decoders) != 1:
        raise _inconsistent(**named)

    log = CaptureLog(
        t="lp/l01/capture-log/1",
        batch_key=batch.batch_key.hex(),
        record_count=proof.record_count,
        objects=tuple(listed),
    )
    data = capture_log_bytes(log)
    key = capture_log_key(batch_scope(capture, run, batch.object_name, cut))
    stored_log = capture.objects.put_once(key, data, _retain_until(capture))
    if (
        stored_log.outcome is PutOutcome.EXISTS
        and capture.objects.get(key, stored_log.version_id) != data
    ):
        raise _inconsistent(**named)
    fact = BatchFact(
        object=batch.object_name,
        batch_key=batch.batch_key.hex(),
        contract_version=batch.contract_version,
        schema_fingerprint=batch.schema_fingerprint,
        record_count=proof.record_count,
        merkle_root=proof.merkle_root.hex(),
        capture_log_sha256=_sha256(data),
        typed=TypedFact(decoder_version=decoders.pop(), logical_sha256=logical_sha256(tables)),
        completeness=proof.verdict.value,
        control_totals=_TOTALS.validate_json(end.control_totals),
        quarantined=proof.quarantined,
    )
    return fact, BatchSeal(batch.batch_key, fact.capture_log_sha256, key, stored_log.version_id)


# ---------------------------------------------------------------- rebuild and export


def _batch(capture: Capture, run: RunKey, obj: str) -> BatchRecord:
    found = [b for b in capture.store.batches(run) if b.object_name == obj]
    if not found or obj not in capture.contracts:
        raise IngestError(ReasonCode.SOURCE_REQUEST_INVALID, object=obj)
    return found[0]


def rebuild_typed(capture: Capture, run: RunKey, obj: str) -> list[pa.Table]:
    """The typed form again, from the original bytes, with ``capture.core`` (AT-15).

    ``capture.decoder`` must name the decoder recorded for the batch.
    """
    batch = _batch(capture, run, obj)
    contract = capture.contracts[obj]
    recorded = {d.decoder for d in capture.store.decoded(run, batch.batch_key)}
    if recorded - {capture.decoder}:
        raise _inconsistent(object=obj)
    dek = capture.data_key(batch)
    k_batch = capture.kms.mac(batch_salt_message(batch.batch_key))
    tables: list[pa.Table] = []
    for chunk in capture.store.landed(run, batch.batch_key):
        stored = capture.objects.get(chunk.object_key, chunk.version_id)
        plain = open_chunk(stored, dek, chunk_aad(chunk.object_key, batch.batch_key, chunk.seq))
        spans = [span for span, _ in frame_records(plain, contract)]
        entries = capture.core.commit(plain, spans, k_batch, chunk.first_pos, contract.fingerprint)
        result = capture.core.decode(plain, contract)
        tables.append(
            typed_table(result.rows, spans, chunk.first_pos, chunk.seq, commitments(entries))
        )
    return tables


def export_bundle(
    capture: Capture, snapshot: SealedSnapshot, obj: str, pos: int, directory: Path
) -> Path:
    """Write the proof bundle of one record. It holds that record's bytes: it is an export
    for an auditor, written where the caller says, and never logged.
    """
    run = snapshot.run
    batch = _batch(capture, run, obj)
    contract = capture.contracts[obj]
    facts = [f for f in snapshot.manifest.batches if f.batch_key == batch.batch_key.hex()]
    if not facts or facts[0].schema_fingerprint != contract.fingerprint:
        raise _inconsistent(object=obj)
    if type(pos) is not int or not 0 <= pos < facts[0].record_count:
        raise IngestError(ReasonCode.CHUNK_POSITION_INVALID, object=obj)
    holding = [
        c
        for c in capture.store.landed(run, batch.batch_key)
        if c.first_pos <= pos < c.first_pos + c.record_count
    ]
    chunk = holding[0]
    stored = capture.objects.get(chunk.object_key, chunk.version_id)
    plain = open_chunk(
        stored, capture.data_key(batch), chunk_aad(chunk.object_key, batch.batch_key, chunk.seq)
    )
    span = [s for s, _ in frame_records(plain, contract)][pos - chunk.first_pos]
    leaves = b"".join(d.leaf_hashes for d in capture.store.decoded(run, batch.batch_key))
    path = inclusion_path([leaves[i : i + _HASH] for i in range(0, len(leaves), _HASH)], pos)
    k_batch = capture.kms.mac(batch_salt_message(batch.batch_key))
    bundle = ProofBundle(
        t="lp/l01/proof-bundle/1",
        signed=snapshot.signed,
        contract=contract.model_dump(mode="json"),
        record=BundleRecord(
            object=obj,
            pos=pos,
            salt=record_salt(k_batch, pos).hex(),
            native_key=span.native_key.hex(),
            original_bytes=plain[span.offset : span.offset + span.length].hex(),
            path=tuple(step.hex() for step in path),
        ),
    )
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"bundle-{obj}-{pos}.json"
    target.write_bytes(canonical_bytes(bundle.model_dump(mode="json", by_alias=True)))
    return target


def export_landing(capture: Capture, snapshot: SealedSnapshot, directory: Path) -> Path:
    """Copy the snapshot's signed manifest, capture logs and stored objects, as stored, into
    ``directory`` (the layout ``lpi-verify batch`` reads). Returns the manifest's path.
    """
    manifest = directory / "manifest.json"
    (directory / "logs").mkdir(parents=True, exist_ok=True)
    manifest.write_bytes(signed_bytes(snapshot.signed))
    for batch in capture.store.batch_seals(snapshot.run):
        data = capture.objects.get(batch.log_key, batch.log_version)
        (directory / "logs" / f"{batch.capture_log_sha256}.json").write_bytes(data)
        for listed in CaptureLog.model_validate_json(data).objects:
            target = directory / "objects" / listed.key
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(capture.objects.get(listed.key, listed.version_id))
    return manifest
