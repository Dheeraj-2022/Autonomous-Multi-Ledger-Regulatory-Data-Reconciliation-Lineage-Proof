"""The write-once landing zone: its storage interface, object names and ``land_chunk``."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Final, Protocol

from ledgerproof.ingestion.errors import IngestError, ReasonCode, is_safe_identifier
from ledgerproof.ingestion.proof.commit import BatchScope, batch_key
from ledgerproof.ingestion.store.crypto import SEAL_OVERHEAD, chunk_aad, open_chunk, seal_chunk
from ledgerproof.ingestion.store.kms import Kms

MAX_OBJECT_BYTES: Final = 80 * 1024 * 1024  # a 64 MiB chunk and room for its sealing
_SEQ_LIMIT: Final = 10**10  # the ten digits of the name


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
