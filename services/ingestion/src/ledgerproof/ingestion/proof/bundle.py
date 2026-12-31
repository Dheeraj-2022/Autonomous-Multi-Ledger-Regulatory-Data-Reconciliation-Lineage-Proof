"""``proof-bundle.v1``: one record, the signed manifest of its batch, and the check of both.

A bundle holds the record's own salt, key and bytes and the sibling hashes of its path, and
nothing of any other record: a sibling hash covers HMAC commitments whose salts stay behind.
The tree size and root come from the signed manifest, never from the bundle (ADR-0009).
Contract: ``docs/contracts/proof-bundle.v1.md``.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from typing import Final, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from ledgerproof.core.canonical import CanonicalizationError, CanonicalValue, canonical_bytes
from ledgerproof.ingestion.proof.commit import leaf_entry
from ledgerproof.ingestion.proof.errors import Failure, VerificationError
from ledgerproof.ingestion.proof.manifest import (
    BatchFact,
    Count,
    Hex64,
    HexBytes,
    Manifest,
    SignedManifest,
    Text,
    signing_message,
)
from ledgerproof.ingestion.proof.merkle import leaf_hash, verify_inclusion
from ledgerproof.ingestion.proof.signing import key_fingerprint, verify_signature

_HEADER: Final = 6  # u32 body length, u16 column count
_LENGTH: Final = 4
_NULL, _VALUE, _MISSING = 0x00, 0x01, 0x02
_MAX_PATH: Final = 64  # a tree of at most 2^53 leaves has a shorter path


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class BundleRecord(_Model):
    object: Text
    pos: Count
    salt: Hex64
    native_key: HexBytes
    original_bytes: HexBytes
    path: tuple[Hex64, ...] = Field(max_length=_MAX_PATH)


class ProofBundle(_Model):
    t: Literal["lp/l01/proof-bundle/1"]
    signed: SignedManifest
    contract: dict[str, JsonValue]  # the schema contract, as its fingerprint was taken
    record: BundleRecord


class _ContractView(BaseModel):
    """What the checker reads from a contract; the rest is only fingerprinted."""

    model_config = ConfigDict(extra="ignore", frozen=True, strict=True)

    class _Field(BaseModel):
        model_config = ConfigDict(extra="ignore", frozen=True, strict=True)
        name: str
        role: str | None = None

    # Lists: a contract arrives as parsed JSON, and strict mode takes no list for a tuple.
    fields: list[_Field] = Field(min_length=1)
    native_key: list[str] = Field(min_length=1)


@dataclass(frozen=True, slots=True)
class FieldLocation:
    """Where one column sits in a record's original bytes. ``offset`` and ``length`` are
    those of the value; for a null or missing column, of its one-byte entry.
    """

    name: str
    state: Literal["value", "null", "missing"]
    offset: int
    length: int
    entry_start: int
    entry_end: int


@dataclass(frozen=True, slots=True)
class RecordReport:
    manifest: Manifest
    batch: BatchFact
    pos: int
    fields: tuple[FieldLocation, ...]


def read_bundle(data: bytes) -> ProofBundle:
    try:
        return ProofBundle.model_validate_json(data)
    except ValidationError:
        raise VerificationError(Failure.DOCUMENT_INVALID) from None


def check_signed(signed: SignedManifest, trusted: str, *, allow_dev_key: bool) -> Manifest:
    """The manifest, if the trusted key signed it. The key in the envelope proves nothing."""
    public = bytes.fromhex(signed.public_key)
    if not hmac.compare_digest(key_fingerprint(public), trusted):
        raise VerificationError(Failure.KEY_NOT_TRUSTED)
    if signed.manifest.signing_key.key_class == "dev-key" and not allow_dev_key:
        raise VerificationError(Failure.DEV_KEY_REFUSED)
    message = signing_message(signed.manifest)
    if not verify_signature(public, message, bytes.fromhex(signed.signature)):
        raise VerificationError(Failure.SIGNATURE_INVALID)
    return signed.manifest


def locate_fields(raw: bytes, count: int) -> list[FieldLocation]:
    """Every column of one ``raw-frame/1`` record, unnamed (``name`` is its index)."""

    def bad() -> VerificationError:
        return VerificationError(Failure.FRAME_INVALID)

    if len(raw) < _HEADER or int.from_bytes(raw[:_LENGTH], "big") != len(raw) - _LENGTH:
        raise bad()
    if int.from_bytes(raw[_LENGTH:_HEADER], "big") != count:
        raise bad()
    found: list[FieldLocation] = []
    at = _HEADER
    for index in range(count):
        if at >= len(raw):
            raise bad()
        tag = raw[at]
        if tag == _VALUE:
            start = at + 1 + _LENGTH
            if start > len(raw):
                raise bad()
            end = start + int.from_bytes(raw[at + 1 : start], "big")
            if end > len(raw):
                raise bad()
            found.append(FieldLocation(str(index), "value", start, end - start, at, end))
            at = end
        elif tag in (_NULL, _MISSING):
            state: Literal["null", "missing"] = "null" if tag == _NULL else "missing"
            found.append(FieldLocation(str(index), state, at, 1, at, at + 1))
            at += 1
        else:
            raise bad()
    if at != len(raw):
        raise bad()
    return found


def _in_close(
    manifest: Manifest, view: _ContractView, raw: bytes, by_name: dict[str, FieldLocation]
) -> bool:
    """The record's own entity, ledger and period are the manifest's, byte for byte.

    A batch may hold records of other closes (its ``control_totals`` name them), so being in
    the batch does not make a record part of the close the manifest is about.
    """
    close = {
        "entity": manifest.legal_entity,
        "ledger": manifest.ledger,
        "period": manifest.period,
    }
    for role, stated in close.items():
        found = [by_name[f.name] for f in view.fields if f.role == role]
        if len(found) != 1 or found[0].state != "value":
            return False
        at = found[0]
        if raw[at.offset : at.offset + at.length] != stated.encode():
            return False
    return True


def verify_record(bundle: ProofBundle, trusted: str, *, allow_dev_key: bool) -> RecordReport:
    """Check the signature, the contract, the record's framing and key, its inclusion, and
    that the record belongs to the close the manifest names.
    """
    manifest = check_signed(bundle.signed, trusted, allow_dev_key=allow_dev_key)
    record = bundle.record
    batches = [b for b in manifest.batches if b.object == record.object]
    if len(batches) != 1:
        raise VerificationError(Failure.BATCH_NOT_FOUND)
    batch = batches[0]
    named = (batch.object, batch.batch_key)

    try:
        # JSON as parsed; a value the canonical form refuses fails below.
        body = canonical_bytes(cast("CanonicalValue", bundle.contract))
        fingerprint = "sha256:" + hashlib.sha256(body).hexdigest()
        view = _ContractView.model_validate(bundle.contract)
    except (CanonicalizationError, ValidationError):
        raise VerificationError(Failure.CONTRACT_MISMATCH, named) from None
    names = [f.name for f in view.fields]
    if fingerprint != batch.schema_fingerprint or not set(view.native_key) <= set(names):
        raise VerificationError(Failure.CONTRACT_MISMATCH, named)

    raw = bytes.fromhex(record.original_bytes)
    try:
        located = locate_fields(raw, len(names))
    except VerificationError:
        raise VerificationError(Failure.FRAME_INVALID, named) from None
    fields = tuple(
        FieldLocation(name, f.state, f.offset, f.length, f.entry_start, f.entry_end)
        for name, f in zip(names, located, strict=True)
    )
    by_name = {f.name: f for f in fields}
    key = b"".join(raw[by_name[k].entry_start : by_name[k].entry_end] for k in view.native_key)
    if key != bytes.fromhex(record.native_key):
        raise VerificationError(Failure.NATIVE_KEY_MISMATCH, named)

    entry = leaf_entry(bytes.fromhex(record.salt), record.pos, key, batch.schema_fingerprint, raw)
    path = [bytes.fromhex(step) for step in record.path]
    root = bytes.fromhex(batch.merkle_root)
    if not verify_inclusion(leaf_hash(entry), record.pos, batch.record_count, path, root):
        raise VerificationError(Failure.NOT_INCLUDED, named)
    if not _in_close(manifest, view, raw, by_name):
        raise VerificationError(Failure.RECORD_NOT_IN_CLOSE, named)
    return RecordReport(manifest=manifest, batch=batch, pos=record.pos, fields=fields)


__all__ = [
    "BundleRecord",
    "FieldLocation",
    "ProofBundle",
    "RecordReport",
    "check_signed",
    "locate_fields",
    "read_bundle",
    "verify_record",
]
