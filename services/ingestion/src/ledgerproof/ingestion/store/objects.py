"""The write-once landing zone: its storage interface, object names and ``land_chunk``.

The order for a batch: ``new_wrapped_data_key``, record the wrapped key, then ``land_chunk``
each chunk with it. A process that dies after a put can then still open what it wrote.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Final, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from botocore.response import URLLib3ProtocolError, URLLib3ReadTimeoutError

from ledgerproof.ingestion.errors import IngestError, ReasonCode, is_safe_identifier
from ledgerproof.ingestion.proof.commit import BatchScope, batch_key
from ledgerproof.ingestion.store.crypto import (
    SEAL_OVERHEAD,
    chunk_aad,
    new_data_key,
    open_chunk,
    seal_chunk,
)
from ledgerproof.ingestion.store.kms import Kms
from ledgerproof.ingestion.store.settings import S3Access

MAX_OBJECT_BYTES: Final = 80 * 1024 * 1024  # a 64 MiB chunk and room for its sealing
_SEQ_LIMIT: Final = 10**10  # the ten digits of the name
_CONNECT_TIMEOUT_S: Final = 5
_READ_TIMEOUT_S: Final = 60
_ATTEMPTS: Final = 3
_PRECONDITION_FAILED: Final = 412
_GET_DEADLINE_S: Final = 300  # for a whole object; one stalled read adds at most its timeout
_READ_PART_BYTES: Final = 64 * 1024
_LIST_PAGE: int = 1000
_HEX64: Final = 64
_LIST_PAGES: Final = 10  # a position with more versions than this is not a landing zone


class PutOutcome(StrEnum):
    CREATED = "CREATED"
    EXISTS = "EXISTS"


@dataclass(frozen=True)
class Stored:
    outcome: PutOutcome
    version_id: str  # of the new object; for ``EXISTS``, of the first one written


class ObjectStore(Protocol):
    """Write once: an object is never replaced or deleted through this interface."""

    def put_once(self, key: str, data: bytes, retain_until: datetime) -> Stored:
        """Store ``data`` locked until ``retain_until``; ``EXISTS`` leaves the old object.

        Refuses more than ``MAX_OBJECT_BYTES``.
        """

    def get(self, key: str, version_id: str) -> bytes:
        """That version and no other: a later write to the key does not change the answer."""


class _Arriving(Protocol):
    def read1(self, amt: int) -> bytes:
        """What has arrived, at most ``amt`` bytes; empty at the end."""


class S3ObjectStore:
    """``ObjectStore`` on an S3 bucket with Object Lock (MinIO on the local stack).

    Each put asks for ``If-None-Match: *`` and a governance lock. Neither binds another
    writer on the local MinIO: a plain put adds a newer version, and the application's
    credentials can lift a lock (R33, ADR-0010). So readers name a version. Failures name
    the bucket, a hash of the key and the HTTP status.
    """

    def __init__(
        self, bucket: str, access: S3Access, *, get_deadline_s: int = _GET_DEADLINE_S
    ) -> None:
        self._bucket = bucket
        self._get_deadline_ns = get_deadline_s * 1_000_000_000
        self._client = boto3.session.Session().client(
            "s3",
            endpoint_url=access.endpoint_url,
            region_name="us-east-1",
            aws_access_key_id=access.access_key,
            aws_secret_access_key=access.secret_key.get_secret_value(),
            config=Config(
                connect_timeout=_CONNECT_TIMEOUT_S,
                read_timeout=_READ_TIMEOUT_S,
                retries={"total_max_attempts": _ATTEMPTS, "mode": "standard"},
                s3={"addressing_style": "path"},
            ),
        )

    def put_once(self, key: str, data: bytes, retain_until: datetime) -> Stored:
        if len(data) > MAX_OBJECT_BYTES:
            raise IngestError(ReasonCode.OBJECT_TOO_LARGE)
        if retain_until.utcoffset() is None:
            raise IngestError(ReasonCode.TIMESTAMP_NOT_AWARE)
        try:
            answer = self._client.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=data,
                IfNoneMatch="*",
                ObjectLockMode="GOVERNANCE",
                ObjectLockRetainUntilDate=retain_until,
            )
        except ClientError as error:
            if _status(error) == _PRECONDITION_FAILED:
                return Stored(PutOutcome.EXISTS, self._first_version(key))
            raise self._failed(key, error) from None
        except BotoCoreError as error:
            raise self._failed(key, error) from None
        return Stored(PutOutcome.CREATED, str(answer["VersionId"]))

    def get(self, key: str, version_id: str) -> bytes:
        """More than ``MAX_OBJECT_BYTES`` is refused unread, and a slow read is cut off."""
        deadline = time.monotonic_ns() + self._get_deadline_ns
        try:
            answer = self._client.get_object(Bucket=self._bucket, Key=key, VersionId=version_id)
            # Entering botocore's body yields the HTTP response under it.
            with answer["Body"] as body:
                if answer["ContentLength"] > MAX_OBJECT_BYTES:
                    raise IngestError(ReasonCode.OBJECT_TOO_LARGE)
                return self._read(key, body, answer["ContentLength"], deadline)
        except (
            ClientError,
            BotoCoreError,
            URLLib3ProtocolError,
            URLLib3ReadTimeoutError,
            OSError,
        ) as error:
            raise self._failed(key, error) from None

    def _read(self, key: str, body: _Arriving, length: int, deadline: int) -> bytes:
        # ``read(n)`` waits until it has n bytes, so a slow sender could hold it for ever;
        # ``read1`` returns what has arrived, which lets the deadline be checked.
        parts = bytearray()
        while len(parts) < length:
            if time.monotonic_ns() > deadline:
                raise self._store_error(key, "deadline")
            part = body.read1(_READ_PART_BYTES)
            if not part:
                raise self._store_error(key, "truncated")
            parts += part
        return bytes(parts)

    def _first_version(self, key: str) -> str:
        """The oldest version of exactly ``key``.

        A listing is ordered by key, so ``key`` comes before longer keys it prefixes, and
        each key's versions are newest first. The markers are opaque: MinIO adds its own
        text to the key marker.
        """
        oldest: str | None = None
        more: dict[str, str] = {}
        try:
            for _ in range(_LIST_PAGES):
                page = self._client.list_object_versions(
                    Bucket=self._bucket, Prefix=key, MaxKeys=_LIST_PAGE, **more
                )
                entries = page.get("Versions", [])
                ours = [str(entry["VersionId"]) for entry in entries if entry["Key"] == key]
                if ours:
                    oldest = ours[-1]
                if len(ours) < len(entries) or not page["IsTruncated"]:
                    if oldest is None:
                        break
                    return oldest
                more = {"KeyMarker": page["NextKeyMarker"]}
                if "NextVersionIdMarker" in page:
                    more["VersionIdMarker"] = page["NextVersionIdMarker"]
        except (ClientError, BotoCoreError) as error:
            raise self._failed(key, error) from None
        raise self._store_error(key, "versions")

    def _failed(self, key: str, error: Exception) -> IngestError:
        status = _status(error) if isinstance(error, ClientError) else None
        return self._store_error(key, "none" if status is None else str(status))

    def _store_error(self, key: str, status: str) -> IngestError:
        return IngestError(
            ReasonCode.OBJECT_STORE_FAILED,
            bucket=self._bucket,
            key_sha256=hashlib.sha256(key.encode()).hexdigest(),
            status=status,
        )


def _status(error: ClientError) -> int | None:
    status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return status if isinstance(status, int) else None


@dataclass(frozen=True)
class LandedChunk:
    """What the caller records, in metadata and in the audit chain."""

    key: str
    version_id: str  # read this version, never "the latest"
    outcome: PutOutcome
    sha256: str = field(repr=False)  # of the plaintext: for metadata, never logged
    ciphertext_length: int  # of the object that is stored


def chunk_object_key(scope: BatchScope, seq: int) -> str:
    """Named by position only, so a name reveals no hash of the content.

    The cut is inside the batch key; its raw value is not in the path.
    """
    return _object_key(scope, seq, "chunks")


def typed_object_key(scope: BatchScope, seq: int) -> str:
    """The typed Parquet of chunk ``seq``, beside the chunk under the same batch."""
    return _object_key(scope, seq, "typed")


def capture_log_key(scope: BatchScope) -> str:
    """The batch's capture log, written when its snapshot is sealed."""
    return f"{_batch_folder(scope)}/capture-log"


def manifest_object_key(tenant: str, entity: str, source: str, manifest_sha256: str) -> str:
    """A signed manifest, stored under its own hash before its snapshot row is written."""
    if not all(is_safe_identifier(part) for part in (tenant, entity, source)):
        raise IngestError(ReasonCode.IDENTIFIER_UNSAFE)
    if not (len(manifest_sha256) == _HEX64 and set(manifest_sha256) <= set("0123456789abcdef")):
        raise IngestError(ReasonCode.CAPTURE_INCONSISTENT)
    return "/".join((tenant, entity, source, "manifests", manifest_sha256))


def _batch_folder(scope: BatchScope) -> str:
    parts = (scope.tenant, scope.entity, scope.source, scope.ledger, scope.object)
    if not all(is_safe_identifier(part) for part in parts):
        raise IngestError(ReasonCode.IDENTIFIER_UNSAFE)
    return "/".join((*parts, f"b-{batch_key(scope).hex()[:32]}"))


def _object_key(scope: BatchScope, seq: int, folder: str) -> str:
    if type(seq) is not int or not 0 <= seq < _SEQ_LIMIT:
        raise IngestError(ReasonCode.CHUNK_POSITION_INVALID)
    return "/".join((_batch_folder(scope), folder, f"{seq:010d}"))


def new_wrapped_data_key(kms: Kms) -> bytes:
    """A batch's new data key, wrapped. Record it before the batch's first ``land_chunk``."""
    return kms.wrap_key(new_data_key())


def land_chunk(
    store: ObjectStore,
    kms: Kms,
    scope: BatchScope,
    seq: int,
    raw: bytes,
    *,
    wrapped_dek: bytes,
    retain_until: datetime,
) -> LandedChunk:
    """Seal ``raw`` under the batch's data key and store it once at its position.

    Landing the same bytes again gives ``EXISTS``. Different bytes at the same position
    mean the source's cut did not hold: ``CUT_VIOLATED``. ``wrapped_dek`` is the batch's
    key from ``new_wrapped_data_key``, already recorded: a retry needs the same one.
    """
    key = chunk_object_key(scope, seq)
    if len(raw) + SEAL_OVERHEAD > MAX_OBJECT_BYTES:
        raise IngestError(ReasonCode.OBJECT_TOO_LARGE)
    dek = kms.unwrap_key(wrapped_dek)
    aad = chunk_aad(key, batch_key(scope), seq)
    sealed = seal_chunk(raw, dek, aad)
    stored = store.put_once(key, sealed, retain_until)
    if stored.outcome is PutOutcome.EXISTS:
        sealed = store.get(key, stored.version_id)
        if open_chunk(sealed, dek, aad) != raw:
            raise IngestError(ReasonCode.CUT_VIOLATED, object=scope.object, seq=str(seq))
    digest = hashlib.sha256(raw).hexdigest()
    return LandedChunk(key, stored.version_id, stored.outcome, digest, len(sealed))
