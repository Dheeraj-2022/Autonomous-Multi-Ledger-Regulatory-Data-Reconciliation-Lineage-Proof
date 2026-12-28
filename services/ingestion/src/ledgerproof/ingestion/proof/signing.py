"""ECDSA P-256 with SHA-256 over a manifest's signing message, and key fingerprints.

Signing happens in the KMS (``ingestion.store.kms``); this module only checks, so the offline
verifier needs no key material but the public key it is told to trust.
"""

from __future__ import annotations

import hashlib

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


def key_fingerprint(public_key_der: bytes) -> str:
    """SHA-256 of the DER SubjectPublicKeyInfo, lowercase hex: what an auditor is given."""
    return hashlib.sha256(public_key_der).hexdigest()


def verify_signature(public_key_der: bytes, message: bytes, signature: bytes) -> bool:
    """True only for a valid P-256 ECDSA-SHA256 signature by that key. Never raises."""
    try:
        key = serialization.load_der_public_key(public_key_der)
    except (ValueError, UnsupportedAlgorithm):
        return False
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        return False
    try:
        key.verify(signature, message, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        return False
    return True


__all__ = ["key_fingerprint", "verify_signature"]
