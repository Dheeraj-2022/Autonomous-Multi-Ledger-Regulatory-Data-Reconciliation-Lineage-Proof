"""The key service interface and its development stand-in. A strict module.

``DevKms`` holds keys in process memory, derived from a seed. It is for ``local`` and ``ci``
only; what it signs is marked ``dev-key``. Its ``wrap_key`` is AES key wrap (RFC 3394),
which is deterministic and checks its own integrity.
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Final, Literal, Protocol, TypeAlias

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.keywrap import InvalidUnwrap, aes_key_unwrap, aes_key_wrap

from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.store.crypto import require_data_key

# Classic TypeAlias: the pinned semgrep cannot parse a PEP 695 `type` statement.
KeyClass: TypeAlias = Literal["kms", "dev-key"]  # noqa: UP040

_DEV_ENVIRONMENTS: Final = frozenset({"local", "ci"})
_SEED_BYTES: Final = 32
# The order of the P-256 group. 48 derived bytes keep the bias of the reduction negligible.
_P256_ORDER: Final = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_SCALAR_SEED_BYTES: Final = 48


class Kms(Protocol):
    """Keys that never leave the service: callers get results, not key material."""

    @property
    def key_class(self) -> KeyClass: ...

    @property
    def key_id(self) -> str: ...

    def mac(self, message: bytes) -> bytes:
        """HMAC-SHA256."""

    def wrap_key(self, dek: bytes) -> bytes: ...

    def unwrap_key(self, wrapped: bytes) -> bytes: ...

    def sign(self, message: bytes) -> bytes:
        """ECDSA P-256 with SHA-256, DER encoded."""

    def public_key(self) -> bytes:
        """SubjectPublicKeyInfo, DER encoded."""


class DevKms:
    """A ``Kms`` for development: the same seed gives the same keys after a restart."""

    key_class: Final[KeyClass] = "dev-key"

    def __init__(self, seed: bytes, *, environment: str) -> None:
        if environment not in _DEV_ENVIRONMENTS:
            raise IngestError(ReasonCode.DEV_KMS_REFUSED)
        if len(seed) != _SEED_BYTES:
            raise IngestError(ReasonCode.DEV_KMS_SEED_INVALID)
        self._mac_key = _derive(seed, b"lp/l01/dev-kms/mac/1", 32)
        self._wrap_key = _derive(seed, b"lp/l01/dev-kms/wrap/1", 32)
        material = _derive(seed, b"lp/l01/dev-kms/sign/1", _SCALAR_SEED_BYTES)
        scalar = int.from_bytes(material, "big") % (_P256_ORDER - 1) + 1
        self._signing_key = ec.derive_private_key(scalar, ec.SECP256R1())
        self._public_key = self._signing_key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        # A fingerprint of the public key, so it tells nothing about the seed.
        self.key_id: Final = "dev-" + hashlib.sha256(self._public_key).hexdigest()[:16]

    def mac(self, message: bytes) -> bytes:
        return hmac.digest(self._mac_key, message, "sha256")

    def wrap_key(self, dek: bytes) -> bytes:
        require_data_key(dek)
        return aes_key_wrap(self._wrap_key, dek)

    def unwrap_key(self, wrapped: bytes) -> bytes:
        try:
            dek = aes_key_unwrap(self._wrap_key, wrapped)
        except (InvalidUnwrap, ValueError):
            raise IngestError(ReasonCode.WRAPPED_KEY_REFUSED) from None
        require_data_key(dek)
        return dek

    def sign(self, message: bytes) -> bytes:
        return self._signing_key.sign(message, ec.ECDSA(hashes.SHA256()))

    def public_key(self) -> bytes:
        return self._public_key


def _derive(seed: bytes, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=None, info=info).derive(seed)
