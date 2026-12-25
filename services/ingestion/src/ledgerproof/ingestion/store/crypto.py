"""AES-256-GCM sealing of landed chunks. A strict module.

Sealed layout, version 1: ``b"LPC1"``, a random 12-byte nonce, then the ciphertext with its
16-byte tag. The additional data names the object path, the batch and the position, so a
chunk moved anywhere else does not open.
"""

from __future__ import annotations

import os
from typing import Final

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.ingestion.errors import IngestError, ReasonCode

DATA_KEY_BYTES: Final = 32
_MAGIC: Final = b"LPC1"
_NONCE_BYTES: Final = 12
_TAG_BYTES: Final = 16
_HEADER_BYTES: Final = len(_MAGIC) + _NONCE_BYTES
SEAL_OVERHEAD: Final = _HEADER_BYTES + _TAG_BYTES


def new_data_key() -> bytes:
    """One per batch. It is stored only wrapped by the KMS."""
    return os.urandom(DATA_KEY_BYTES)


def require_data_key(dek: bytes) -> None:
    """AESGCM also takes 16 and 24 bytes, which would silently weaken the cipher."""
    if len(dek) != DATA_KEY_BYTES:
        raise IngestError(ReasonCode.DATA_KEY_INVALID)


def chunk_aad(path: str, batch_key: bytes, seq: int) -> bytes:
    return canonical_bytes(
        {"t": "lp/l01/chunk-aad/1", "path": path, "batch_key": batch_key.hex(), "seq": seq}
    )


def seal_chunk(plain: bytes, dek: bytes, aad: bytes) -> bytes:
    require_data_key(dek)
    nonce = os.urandom(_NONCE_BYTES)
    return _MAGIC + nonce + AESGCM(dek).encrypt(nonce, plain, aad)


def open_chunk(sealed: bytes, dek: bytes, aad: bytes) -> bytes:
    """The plaintext, or ``CHUNK_UNOPENABLE``: never a partial or unauthenticated result."""
    require_data_key(dek)
    if len(sealed) < SEAL_OVERHEAD or not sealed.startswith(_MAGIC):
        raise IngestError(ReasonCode.CHUNK_UNOPENABLE)
    nonce = sealed[len(_MAGIC) : _HEADER_BYTES]
    try:
        return AESGCM(dek).decrypt(nonce, sealed[_HEADER_BYTES:], aad)
    except InvalidTag:
        raise IngestError(ReasonCode.CHUNK_UNOPENABLE) from None
