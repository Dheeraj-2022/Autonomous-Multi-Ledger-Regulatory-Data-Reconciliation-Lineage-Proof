"""Keyed record commitments (ADR-0009). The bytes are frozen once a snapshot is signed."""

from __future__ import annotations

import hashlib
import hmac
import json
import pickle
import traceback
from collections.abc import Callable
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal
from pathlib import Path

import pytest

from ledgerproof.ingestion.proof.commit import (
    BatchScope,
    batch_key,
    batch_salt_message,
    leaf_entry,
    record_salt,
)
from ledgerproof.ingestion.proof.errors import ProofError, ProofReason
from ledgerproof.ingestion.proof.merkle import leaf_hash, merkle_root

VECTOR_FILE = Path(__file__).parent / "vectors" / "leaf_v1.json"
VECTORS = json.loads(VECTOR_FILE.read_text(encoding="utf-8"))
# Frozen: a change to the file needs a new format version, not a new digest here.
VECTOR_SHA256 = "c86a6ab78c7f87dbe0af5e781581b97fce3576b7021de809218c159d21d029a4"
STRING_FIELDS = (
    "tenant",
    "entity",
    "source",
    "ledger",
    "object",
    "period",
    "cut_kind",
    "cut_value",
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
    first = VECTORS["records"][0]
    entry = leaf_entry(
        record_salt(k_batch, 0),
        0,
        bytes.fromhex(first["native_key"]),
        VECTORS["schema"],
        bytes.fromhex(first["raw"]),
    )
    assert entry == VECTORS["first_entry_by_hand"].encode("ascii")


def test_frozen_vector_file_is_unchanged() -> None:
    assert hashlib.sha256(VECTOR_FILE.read_bytes()).hexdigest() == VECTOR_SHA256


def test_batch_key_preimage_typed_by_hand() -> None:
    """No ``canonical_bytes`` on the expected side: names, order and types are all typed here."""
    preimage = (
        b'{"close_epoch":1,"cut":{"kind":"snapshot","value":"00000003-0000001B-1"},'
        b'"entity":"entity-1","ledger":"GL","object":"journal_line","period":"2026-11",'
        b'"source":"sim_gl","t":"lp/l01/batch/1","tenant":"tenant-a"}'
    )
    scope = replace(SCOPE, cut_value="00000003-0000001B-1")
    assert batch_key(scope) == hashlib.sha256(preimage).digest()


def test_entry_at_position_one_typed_by_hand() -> None:
    """Position 1, where the byte order of ``u64be`` shows."""
    salt = record_salt(K_BATCH, 1)
    message = b"lp/l01/salt/1\x00\x00\x00\x00\x00\x00\x00\x01"
    assert salt == hmac.new(K_BATCH, message, hashlib.sha256).digest()
    expected = (
        b'{"commitment":"2193a056ddfcf03142f1d5c8bdcbda08681a9e54045f53eeccf5336967a35181",'
        b'"key":"34bf260821c7e6be24a7ca21b92ff2d6e211a2e2500dd01d6f2a923bf9493804",'
        b'"pos":1,'
        b'"schema":"sha256:abababababababababababababababababababababababababababababababab",'
        b'"t":"lp/l01/leaf/1"}'
    )
    assert leaf_entry(salt, 1, b"", "sha256:" + "ab" * 32, b"") == expected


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


@pytest.mark.parametrize("field", STRING_FIELDS)
@pytest.mark.parametrize("value", [None, Decimal(5), 7, 1.5, b"GL"])
def test_mistyped_string_field_is_refused(field: str, value: object) -> None:
    with pytest.raises(ProofError, match=r"^batch scope field has the wrong type$"):
        replace(SCOPE, **{field: value})  # type: ignore[arg-type]


@pytest.mark.parametrize("epoch", [None, Decimal(1), 1.0, True, "1"])
def test_mistyped_close_epoch_is_refused(epoch: object) -> None:
    with pytest.raises(ProofError, match=r"^batch scope field has the wrong type$"):
        replace(SCOPE, close_epoch=epoch)  # type: ignore[arg-type]


def test_reason_survives_pickling() -> None:
    pickled = pickle.dumps(ProofError(ProofReason.POSITION))
    error = pickle.loads(pickled)  # noqa: S301 (bytes made on the line above)
    assert error.reason is ProofReason.POSITION
    assert str(error) == "position is out of range"


def test_free_text_is_not_a_reason() -> None:
    """mypy refuses it too: the ignore below would be reported as unused otherwise."""
    with pytest.raises(AttributeError):
        ProofError("ab" * 32)  # type: ignore[arg-type]


@pytest.mark.parametrize("epoch", [0, -1, 2**53])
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


# One call for each parameter that must be ``bytes``, with every other argument good.
BYTES_ARGUMENTS: dict[str, Callable[[bytes], bytes]] = {
    "k_batch": lambda bad: record_salt(bad, 0),
    "batch_key": batch_salt_message,
    "salt": lambda bad: leaf_entry(bad, 0, b"k", SCHEMA, b"r"),
    "native_key": lambda bad: leaf_entry(bytes(32), 0, bad, SCHEMA, b"r"),
    "raw": lambda bad: leaf_entry(bytes(32), 0, b"k", SCHEMA, bad),
}


@pytest.mark.parametrize("bad", [None, 1.0, True, "0" * 32, bytearray(32)])
@pytest.mark.parametrize("name", BYTES_ARGUMENTS)
def test_argument_that_is_not_bytes_is_refused(name: str, bad: object) -> None:
    call = BYTES_ARGUMENTS[name]
    with pytest.raises(ProofError, match=r"^argument has the wrong type$"):
        call(bad)  # type: ignore[arg-type]


@pytest.mark.parametrize("pos", [None, 1.0, True, False, "0", b"0"])
def test_position_that_is_not_an_int_is_refused(pos: object) -> None:
    with pytest.raises(ProofError, match=r"^argument has the wrong type$"):
        record_salt(K_BATCH, pos)  # type: ignore[arg-type]
    with pytest.raises(ProofError, match=r"^argument has the wrong type$"):
        leaf_entry(bytes(32), pos, b"k", SCHEMA, b"r")  # type: ignore[arg-type]


@pytest.mark.parametrize("schema", [None, 1.0, True, SCHEMA.encode(), bytearray(SCHEMA.encode())])
def test_schema_that_is_not_a_str_is_refused(schema: object) -> None:
    with pytest.raises(ProofError, match=r"^argument has the wrong type$"):
        leaf_entry(bytes(32), 0, b"k", schema, b"r")  # type: ignore[arg-type]


@pytest.mark.parametrize("pos", [-1, 2**53, 2**64])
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
