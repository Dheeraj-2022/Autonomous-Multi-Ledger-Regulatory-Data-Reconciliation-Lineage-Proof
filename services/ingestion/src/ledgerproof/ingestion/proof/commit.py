"""Per-record keyed commitments and the Merkle leaf entry (ADR-0009).

These bytes cannot change once a snapshot is signed: a change needs a new ``/2`` tag.
Every HMAC is HMAC-SHA256. ``K_batch`` is made elsewhere (a KMS MAC over
``batch_salt_message``) and is only ever an input here.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from typing import Final

from ledgerproof.core.canonical import MAX_SAFE_INTEGER, CanonicalizationError, canonical_bytes
from ledgerproof.ingestion.proof.errors import ProofError, ProofReason

_KEY_BYTES: Final = 32
# ``pos`` is a JSON integer in the leaf entry, so it has the canonical form's limit.
_MAX_POSITION: Final = MAX_SAFE_INTEGER
_FINGERPRINT: Final = re.compile(r"sha256:[0-9a-f]{64}")


@dataclass(frozen=True)
class BatchScope:
    """What one batch of records was read from, and at which cut."""

    tenant: str
    entity: str
    source: str
    ledger: str
    object: str
    period: str
    close_epoch: int
    cut_kind: str
    cut_value: str

    def __post_init__(self) -> None:
        # Exact types: ``None``, a Decimal or a number would hash to a different preimage.
        strings: tuple[object, ...] = (
            self.tenant,
            self.entity,
            self.source,
            self.ledger,
            self.object,
            self.period,
            self.cut_kind,
            self.cut_value,
        )
        if type(self.close_epoch) is not int or any(type(value) is not str for value in strings):
            raise ProofError(ProofReason.SCOPE_TYPE)
        if not 1 <= self.close_epoch <= MAX_SAFE_INTEGER:
            raise ProofError(ProofReason.CLOSE_EPOCH_RANGE)


def batch_key(scope: BatchScope) -> bytes:
    """The 32-byte name of a batch. Its salts, and so its commitments, follow from it."""
    try:
        body = canonical_bytes(
            {
                "t": "lp/l01/batch/1",
                "tenant": scope.tenant,
                "entity": scope.entity,
                "source": scope.source,
                "ledger": scope.ledger,
                "object": scope.object,
                "period": scope.period,
                "close_epoch": scope.close_epoch,
                "cut": {"kind": scope.cut_kind, "value": scope.cut_value},
            }
        )
    except CanonicalizationError:
        raise ProofError(ProofReason.SCOPE_FORM) from None
    return hashlib.sha256(body).digest()


def batch_salt_message(batch_key: bytes) -> bytes:
    """What the KMS MACs to produce ``K_batch``."""
    _require_32(batch_key, ProofReason.BATCH_KEY_LENGTH)
    return b"lp/l01/batch-salt/1" + batch_key


def record_salt(k_batch: bytes, pos: int) -> bytes:
    """The salt of one record: opening it reveals nothing about its neighbours."""
    _require_32(k_batch, ProofReason.K_BATCH_LENGTH)
    _require_position(pos)
    return _mac(k_batch, b"lp/l01/salt/1" + pos.to_bytes(8, "big"))


def leaf_entry(salt: bytes, pos: int, native_key: bytes, schema: str, raw: bytes) -> bytes:
    """The canonical entry of one record. ``merkle.leaf_hash`` turns it into its leaf.

    ``pos`` starts at 0 and is the leaf's index in the tree. ``schema`` is the schema
    fingerprint, ``sha256:`` and 64 lowercase hex characters.
    """
    _require_32(salt, ProofReason.SALT_LENGTH)
    _require_position(pos)
    _require_type(native_key, bytes)
    _require_type(raw, bytes)
    _require_type(schema, str)
    if _FINGERPRINT.fullmatch(schema) is None:
        raise ProofError(ProofReason.FINGERPRINT)
    return canonical_bytes(
        {
            "t": "lp/l01/leaf/1",
            "pos": pos,
            "key": _mac(salt, b"lp/l01/key/1" + native_key).hex(),
            "schema": schema,
            "commitment": _mac(salt, b"lp/l01/rec/1" + raw).hex(),
        }
    )


def _mac(key: bytes, message: bytes) -> bytes:
    return hmac.digest(key, message, "sha256")


def _require_type(value: object, expected: type) -> None:
    """Exact types only: ``True`` is not a position and a ``bytearray`` is not ``bytes``."""
    if type(value) is not expected:
        raise ProofError(ProofReason.ARGUMENT_TYPE)


def _require_32(value: bytes, reason: ProofReason) -> None:
    _require_type(value, bytes)
    if len(value) != _KEY_BYTES:
        raise ProofError(reason)


def _require_position(pos: int) -> None:
    _require_type(pos, int)
    if not 0 <= pos <= _MAX_POSITION:
        raise ProofError(ProofReason.POSITION)
