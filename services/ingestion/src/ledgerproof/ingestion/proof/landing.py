"""The capture log of a batch, and the check of an exported landing zone against it (AT-5).

A batch's capture log lists every object the batch stored, sealed chunks and typed Parquet,
with the SHA-256 and length of the stored bytes. The signed manifest carries the log's own
SHA-256, so changing any byte of any object, or of the log, fails the check of that batch
without a key or a database. Proving what the bytes *mean* needs the batch's data key: that
check runs on the platform (AT-15).

An exported landing zone is a directory: ``logs/<capture_log_sha256>.json`` per batch and
``objects/<object key>`` per object.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.ingestion.proof.errors import Failure, VerificationError
from ledgerproof.ingestion.proof.manifest import BatchFact, Count, Hex64, Manifest, Text

_SEGMENT: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_READ_BYTES: Final = 1024 * 1024
ObjectKey = Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class LogObject(_Model):
    role: Literal["chunk", "typed"]
    seq: Count
    key: ObjectKey
    version_id: Text
    sha256: Hex64
    length: Count


class CaptureLog(_Model):
    t: Literal["lp/l01/capture-log/1"]
    batch_key: Hex64
    record_count: Count
    objects: tuple[LogObject, ...] = Field(max_length=1_000_000)


def capture_log_bytes(log: CaptureLog) -> bytes:
    return canonical_bytes(log.model_dump(mode="json"))


def _batch_folder(batch_key: str) -> str:
    return f"b-{batch_key[:32]}"


def _safe_path(key: str, batch_key: str) -> bool:
    """A relative path of plain segments, inside the batch's own folder."""
    segments = key.split("/")
    return all(_SEGMENT.fullmatch(s) for s in segments) and _batch_folder(batch_key) in segments


def _digest(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while block := stream.read(_READ_BYTES):
            digest.update(block)
            size += len(block)
    return digest.hexdigest(), size


def _read_log(directory: Path, batch: BatchFact) -> CaptureLog:
    named = (batch.object, batch.batch_key)
    path = directory / "logs" / f"{batch.capture_log_sha256}.json"
    try:
        data = path.read_bytes()
    except OSError:
        raise VerificationError(Failure.LOG_MISSING, named) from None
    if hashlib.sha256(data).hexdigest() != batch.capture_log_sha256:
        raise VerificationError(Failure.LOG_MISMATCH, named)
    try:
        log = CaptureLog.model_validate_json(data)
    except ValidationError:
        raise VerificationError(Failure.LOG_MISMATCH, named) from None
    chunks = [o.seq for o in log.objects if o.role == "chunk"]
    if (
        log.batch_key != batch.batch_key
        or log.record_count != batch.record_count
        or chunks != list(range(len(chunks)))
        or (batch.record_count > 0 and not chunks)
        or not all(_safe_path(o.key, batch.batch_key) for o in log.objects)
    ):
        raise VerificationError(Failure.LOG_MISMATCH, named)
    return log


def verify_landing(manifest: Manifest, directory: Path) -> list[tuple[BatchFact, int]]:
    """Each batch with the number of objects checked. The first difference raises."""
    checked: list[tuple[BatchFact, int]] = []
    for batch in manifest.batches:
        named = (batch.object, batch.batch_key)
        log = _read_log(directory, batch)
        for listed in log.objects:
            path = directory / "objects" / listed.key
            try:
                digest, size = _digest(path)
            except OSError:
                raise VerificationError(Failure.OBJECT_MISSING, named) from None
            if (digest, size) != (listed.sha256, listed.length):
                raise VerificationError(Failure.OBJECT_MISMATCH, named)
        checked.append((batch, len(log.objects)))
    return checked


__all__ = ["CaptureLog", "LogObject", "capture_log_bytes", "verify_landing"]
