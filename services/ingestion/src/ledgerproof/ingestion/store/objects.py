"""The write-once landing zone: its storage interface, object names and ``land_chunk``."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Final, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from ledgerproof.ingestion.errors import IngestError, ReasonCode, is_safe_identifier
from ledgerproof.ingestion.proof.commit import BatchScope, batch_key
from ledgerproof.ingestion.store.crypto import SEAL_OVERHEAD, chunk_aad, open_chunk, seal_chunk
from ledgerproof.ingestion.store.kms import Kms
from ledgerproof.ingestion.store.settings import S3Access

MAX_OBJECT_BYTES: Final = 80 * 1024 * 1024  # a 64 MiB chunk and room for its sealing
_SEQ_LIMIT: Final = 10**10  # the ten digits of the name
_CONNECT_TIMEOUT_S: Final = 5
_READ_TIMEOUT_S: Final = 60
_ATTEMPTS: Final = 3
_PRECONDITION_FAILED: Final = 412


class PutOutcome(StrEnum):
    CREATED = "CREATED"
    EXISTS = "EXISTS"


class ObjectStore(Protocol):
    """Write once: an object is never replaced or deleted through this interface."""

    def put_once(self, key: str, data: bytes, retain_until: datetime) -> PutOutcome:
        """Store ``data`` locked until ``retain_until``; ``EXISTS`` leaves the old object.

        Refuses more than ``MAX_OBJECT_BYTES``.
        """

    def get(self, key: str) -> bytes: ...


class S3ObjectStore:
    """``ObjectStore`` on an S3 bucket with Object Lock (MinIO on the local stack).

    Write-once rests on ``If-None-Match: *``, which this class always sends; the lock keeps
    every stored version until its retention ends. Failures name the bucket, a hash of the
    key and the HTTP status.
    """

    def __init__(self, bucket: str, access: S3Access) -> None:
        self._bucket = bucket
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

    def put_once(self, key: str, data: bytes, retain_until: datetime) -> PutOutcome:
        if len(data) > MAX_OBJECT_BYTES:
            raise IngestError(ReasonCode.OBJECT_TOO_LARGE)
        if retain_until.utcoffset() is None:
            raise IngestError(ReasonCode.TIMESTAMP_NOT_AWARE)
        try:
            self._client.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=data,
                IfNoneMatch="*",
                ObjectLockMode="GOVERNANCE",
                ObjectLockRetainUntilDate=retain_until,
            )
        except ClientError as error:
            if _status(error) == _PRECONDITION_FAILED:
                return PutOutcome.EXISTS
            raise self._failed(key, error) from None
        except BotoCoreError as error:
            raise self._failed(key, error) from None
        return PutOutcome.CREATED

    def get(self, key: str) -> bytes:
        """The newest version. More than ``MAX_OBJECT_BYTES`` is refused unread."""
        try:
            answer = self._client.get_object(Bucket=self._bucket, Key=key)
            with answer["Body"] as body:
                if answer["ContentLength"] > MAX_OBJECT_BYTES:
                    raise IngestError(ReasonCode.OBJECT_TOO_LARGE)
                return bytes(body.read())
        except (ClientError, BotoCoreError) as error:
            raise self._failed(key, error) from None

    def _failed(self, key: str, error: ClientError | BotoCoreError) -> IngestError:
        status = _status(error) if isinstance(error, ClientError) else None
        return IngestError(
            ReasonCode.OBJECT_STORE_FAILED,
            bucket=self._bucket,
            key_sha256=hashlib.sha256(key.encode()).hexdigest(),
            status="none" if status is None else str(status),
        )


def _status(error: ClientError) -> int | None:
    status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return status if isinstance(status, int) else None


@dataclass(frozen=True)
class LandedChunk:
    """What the caller records, in metadata and in the audit chain."""

    key: str
    outcome: PutOutcome
    sha256: str = field(repr=False)  # of the plaintext: for metadata, never logged
    ciphertext_length: int  # of the object that is stored
    wrapped_key: bytes = field(repr=False)


def chunk_object_key(scope: BatchScope, seq: int) -> str:
    """Named by position only, so a name reveals no hash of the content.

    The cut is inside the batch key; its raw value is not in the path.
    """
    parts = (scope.tenant, scope.entity, scope.source, scope.ledger, scope.object)
    if not all(is_safe_identifier(part) for part in parts):
        raise IngestError(ReasonCode.IDENTIFIER_UNSAFE)
    if type(seq) is not int or not 0 <= seq < _SEQ_LIMIT:
        raise IngestError(ReasonCode.CHUNK_POSITION_INVALID)
    return "/".join((*parts, f"b-{batch_key(scope).hex()[:32]}", "chunks", f"{seq:010d}"))


def land_chunk(
    store: ObjectStore,
    kms: Kms,
    scope: BatchScope,
    seq: int,
    raw: bytes,
    *,
    dek: bytes,
    retain_until: datetime,
) -> LandedChunk:
    """Seal ``raw`` under the batch's data key and store it once at its position.

    Landing the same bytes again gives ``EXISTS``. Different bytes at the same position
    mean the source's cut did not hold: ``CUT_VIOLATED``. The caller must have stored the
    wrapped data key before the first chunk, or a retry cannot open what is there.
    """
    key = chunk_object_key(scope, seq)
    if len(raw) + SEAL_OVERHEAD > MAX_OBJECT_BYTES:
        raise IngestError(ReasonCode.OBJECT_TOO_LARGE)
    wrapped = kms.wrap_key(dek)
    aad = chunk_aad(key, batch_key(scope), seq)
    sealed = seal_chunk(raw, dek, aad)
    outcome = store.put_once(key, sealed, retain_until)
    if outcome is PutOutcome.EXISTS:
        sealed = store.get(key)
        if open_chunk(sealed, dek, aad) != raw:
            raise IngestError(ReasonCode.CUT_VIOLATED, object=scope.object, seq=str(seq))
    return LandedChunk(key, outcome, hashlib.sha256(raw).hexdigest(), len(sealed), wrapped)
