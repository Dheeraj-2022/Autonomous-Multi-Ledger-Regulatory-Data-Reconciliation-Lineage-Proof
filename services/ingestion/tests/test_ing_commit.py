"""Keyed record commitments (ADR-0009). The bytes are frozen once a snapshot is signed."""

from __future__ import annotations

import json
import traceback
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

import pytest

from ledgerproof.ingestion.proof.commit import (
    BatchScope,
    batch_key,
    batch_salt_message,
    leaf_entry,
    record_salt,
)
from ledgerproof.ingestion.proof.errors import ProofError
from ledgerproof.ingestion.proof.merkle import leaf_hash, merkle_root

VECTORS = json.loads(
    (Path(__file__).parent / "vectors" / "leaf_v1.json").read_text(encoding="utf-8")
)
K_BATCH = bytes(range(32))
SCHEMA = "sha256:" + "0f" * 32
SCOPE = BatchScope(
    tenant="tenant-a",
    entity="entity-1",
    source="sim_gl",
    ledger="GL",
    object="journal_line",
    period="2026-11",
    close_epoch=1,
    cut_kind="snapshot",
    cut_value="cut-1",
)


def _entry(pos: int, native_key: bytes, raw: bytes) -> bytes:
    return leaf_entry(record_salt(K_BATCH, pos), pos, native_key, SCHEMA, raw)


def test_frozen_vectors() -> None:
    """``vectors/leaf_v1.json`` never changes; a new format needs a new version."""
    for batch in VECTORS["batches"]:
        key = batch_key(BatchScope(**batch["scope"]))
        assert key.hex() == batch["batch_key"]
        assert batch_salt_message(key).hex() == batch["batch_salt_message"]
    k_batch = bytes.fromhex(VECTORS["k_batch"])
    for record in VECTORS["records"]:
        salt = record_salt(k_batch, record["pos"])
        assert salt.hex() == record["salt"]
        entry = leaf_entry(
            salt,
            record["pos"],
            bytes.fromhex(record["native_key"]),
            VECTORS["schema"],
            bytes.fromhex(record["raw"]),
        )
        assert entry == record["entry"].encode("ascii")
        assert leaf_hash(entry).hex() == record["leaf_hash"]
    assert VECTORS["records"][0]["entry"] == VECTORS["first_entry_by_hand"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("tenant", "tenant-b"),
        ("entity", "entity-2"),
        ("source", "other"),
        ("ledger", "AP"),
        ("object", "journal_header"),
        ("period", "2026-12"),
        ("close_epoch", 2),
        ("cut_kind", "scn"),
        ("cut_value", "cut-2"),
    ],
)
def test_every_scope_field_changes_the_batch_key(field: str, value: str | int) -> None:
    changed = replace(SCOPE, **{field: value})  # type: ignore[arg-type]
    assert batch_key(changed) != batch_key(SCOPE)


def test_scope_is_frozen() -> None:
    with pytest.raises(FrozenInstanceError):
        SCOPE.ledger = "AP"  # type: ignore[misc]


@pytest.mark.parametrize("epoch", [0, -1, True, 2**53])
def test_close_epoch_is_refused(epoch: int) -> None:
    with pytest.raises(ProofError, match=r"^close_epoch is out of range$"):
        replace(SCOPE, close_epoch=epoch)


def test_scope_without_a_canonical_form_is_refused_without_its_value() -> None:
    unencodable = "secret-\ud800"  # kept off the raising line, which the traceback quotes
    with pytest.raises(ProofError) as caught:
        batch_key(replace(SCOPE, cut_value=unencodable))
    assert str(caught.value) == "batch scope has no canonical form"
    assert "secret" not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize("length", [0, 31, 33])
def test_keys_of_the_wrong_length_are_refused(length: int) -> None:
    with pytest.raises(ProofError, match=r"^k_batch is not 32 bytes$"):
        record_salt(bytes(length), 0)
    with pytest.raises(ProofError, match=r"^salt is not 32 bytes$"):
        leaf_entry(bytes(length), 0, b"k", SCHEMA, b"r")
    with pytest.raises(ProofError, match=r"^batch key is not 32 bytes$"):
        batch_salt_message(bytes(length))


@pytest.mark.parametrize("pos", [-1, 2**53, 2**64, True, False])
def test_position_is_refused(pos: int) -> None:
    with pytest.raises(ProofError, match=r"^position is out of range$"):
        record_salt(K_BATCH, pos)
    with pytest.raises(ProofError, match=r"^position is out of range$"):
        leaf_entry(bytes(32), pos, b"k", SCHEMA, b"r")


def test_largest_position_is_accepted() -> None:
    assert json.loads(_entry(2**53 - 1, b"k", b"r"))["pos"] == 2**53 - 1


@pytest.mark.parametrize(
    "schema",
    [
        "",
        "0f" * 32,
        "sha256:" + "0F" * 32,
        "sha256:" + "0f" * 31,
        "sha256:" + "0f" * 32 + "0",
        "sha256:" + "0f" * 32 + "\n",
        "SHA256:" + "0f" * 32,
        "sha256:" + "0g" * 32,
    ],
)
def test_schema_fingerprint_form_is_refused(schema: str) -> None:
    with pytest.raises(ProofError, match=r"^schema fingerprint is malformed$"):
        leaf_entry(bytes(32), 0, b"k", schema, b"r")


def test_entry_holds_no_original_value() -> None:
    entry = _entry(0, b"ACCOUNT-KEY", b"ACCOUNT-VALUE")
    assert b"ACCOUNT" not in entry
    assert sorted(json.loads(entry)) == ["commitment", "key", "pos", "schema", "t"]


def test_key_and_record_commitments_are_separated() -> None:
    entry = json.loads(_entry(0, b"same", b"same"))
    assert entry["key"] != entry["commitment"]


def test_same_bytes_at_two_positions_have_different_commitments() -> None:
    first, second = (json.loads(_entry(pos, b"k", b"r")) for pos in (0, 1))
    assert first["commitment"] != second["commitment"]
    assert first["key"] != second["key"]


def test_swapped_records_change_root() -> None:
    one, two = (b"key-1", b"row-1"), (b"key-2", b"row-2")
    straight = merkle_root([_entry(0, *one), _entry(1, *two)])
    swapped = merkle_root([_entry(0, *two), _entry(1, *one)])
    assert straight != swapped
