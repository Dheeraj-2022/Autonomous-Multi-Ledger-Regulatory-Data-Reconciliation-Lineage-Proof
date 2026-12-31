"""``snapshot-manifest.v1``: the signed facts of one sealed snapshot (ADR-0009).

A manifest is hashed and signed as ``canonical_bytes`` of its JSON form, field names as
written here (``from``, ``to``, ``class``). It travels inside a signed envelope that carries the
signature and the public key; the key is never trusted because it is there: the verifier is
given the fingerprint it trusts. Contract: ``docs/contracts/snapshot-manifest.v1.md``.
"""

from __future__ import annotations

import hashlib
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from ledgerproof.core.canonical import MAX_SAFE_INTEGER, canonical_bytes
from ledgerproof.ingestion.proof.errors import Failure, VerificationError

SIGNING_TAG: Final = b"lp/l01/manifest/1\n"

Hex64 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
# A record is at most 16 MiB (raw-frame/1), so its hex is at most twice that.
HexBytes = Annotated[
    str, StringConstraints(pattern=r"^(?:[0-9a-f]{2})*$", max_length=2 * 16 * 1024 * 1024)
]
Fingerprint = Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")]
# Printable ASCII only: a manifest's text reaches an auditor's terminal.
Text = Annotated[str, StringConstraints(pattern=r"^[ -~]{1,256}$")]
# A name as a source holds it, in any script, and possibly empty. It never holds a control
# character or one that hides or reorders text; U+200C and U+200D stay legal, because Indic
# scripts spell with them. The JSON Schema has the same pattern.
Name = Annotated[
    str,
    StringConstraints(
        pattern=r"^[^\u0000-\u001f\u007f-\u009f\u00ad\u061c\u180e\u200b\u200e\u200f"
        r"\u2028-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb]{0,256}$"
    ),
]
Timestamp = Annotated[
    str,
    StringConstraints(
        pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z$"
    ),
]
Count = Annotated[int, Field(ge=0, le=MAX_SAFE_INTEGER)]
Positive = Annotated[int, Field(ge=1, le=MAX_SAFE_INTEGER)]
Verdict = Literal["COMPLETE", "INCOMPLETE", "UNPROVABLE"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, populate_by_name=True)


class CutFact(_Model):
    kind: Text
    value: Text
    strength: Literal["SNAPSHOT", "QUIESCED", "HIGH_WATER"]


class Identity(_Model):
    """The one identity a run acted as: a person's or a workload's."""

    kind: Literal["user", "workload"]
    subject: Text


class CaptureWindow(_Model):
    start: Timestamp = Field(alias="from")
    end: Timestamp = Field(alias="to")


class Software(_Model):
    connector: Text
    decoder: Text
    record_core: Text


class TypedFact(_Model):
    """The decoder that made the typed form, and the digest of its rows (not its bytes)."""

    decoder_version: Text
    logical_sha256: Hex64


class TotalFact(_Model):
    """A figure the source stated, about any scope in the batch: the names are the source's
    own. ``unscaled`` is a decimal integer string.
    """

    total_name: Literal["debit", "credit", "line_count"]
    independence: Literal["LEDGER_BALANCE", "FILE_TRAILER", "SOURCE_AGGREGATE"]
    legal_entity: Name
    ledger: Name
    period: Name
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] | None
    unscaled: Annotated[str, StringConstraints(pattern=r"^-?(?:0|[1-9][0-9]{0,79})$")]
    scale: Annotated[int, Field(ge=0, le=38)]


class BatchFact(_Model):
    object: Text
    batch_key: Hex64
    contract_version: Positive
    schema_fingerprint: Fingerprint
    record_count: Count
    merkle_root: Hex64
    capture_log_sha256: Hex64
    typed: TypedFact
    completeness: Verdict
    control_totals: tuple[TotalFact, ...]
    quarantined: Count


class SigningKey(_Model):
    id: Text
    key_class: Literal["kms", "dev-key"] = Field(alias="class")


class Release(_Model):
    """Who released a held snapshot, and why. Phase 1 seals only ``COMPLETE``: always null."""

    by: Identity
    reason: Text
    at: Timestamp


class Manifest(_Model):
    tenant_id: Text
    legal_entity: Text
    source_id: Text
    ledger: Text
    period: Text
    close_epoch: Positive
    snapshot_version: Positive
    supersedes: Positive | None
    prev_manifest_sha256: Hex64 | None
    cut: CutFact
    status: Verdict
    acting_identity: Identity
    capture: CaptureWindow
    software: Software
    batches: tuple[BatchFact, ...] = Field(min_length=1)
    release: Release | None
    signing_key: SigningKey


class SignedManifest(_Model):
    """What is stored and exported: the manifest, its signature and the signer's public key."""

    t: Literal["lp/l01/signed-manifest/1"]
    manifest: Manifest
    signature: HexBytes
    public_key: HexBytes


def manifest_bytes(manifest: Manifest) -> bytes:
    return canonical_bytes(manifest.model_dump(mode="json", by_alias=True))


def manifest_sha256(manifest: Manifest) -> str:
    return hashlib.sha256(manifest_bytes(manifest)).hexdigest()


def signing_message(manifest: Manifest) -> bytes:
    """``"lp/l01/manifest/1\\n" || canonical_bytes(manifest)``: what the key signs."""
    return SIGNING_TAG + manifest_bytes(manifest)


def signed_bytes(signed: SignedManifest) -> bytes:
    return canonical_bytes(signed.model_dump(mode="json", by_alias=True))


def read_signed(data: bytes) -> SignedManifest:
    """Parse an envelope. Anything that is not exactly one is ``DOCUMENT_INVALID``."""
    try:
        return SignedManifest.model_validate_json(data)
    except ValidationError:
        raise VerificationError(Failure.DOCUMENT_INVALID) from None


__all__ = [
    "SIGNING_TAG",
    "BatchFact",
    "CaptureWindow",
    "CutFact",
    "Identity",
    "Manifest",
    "Release",
    "SignedManifest",
    "SigningKey",
    "Software",
    "TotalFact",
    "TypedFact",
    "manifest_bytes",
    "manifest_sha256",
    "read_signed",
    "signed_bytes",
    "signing_message",
]
