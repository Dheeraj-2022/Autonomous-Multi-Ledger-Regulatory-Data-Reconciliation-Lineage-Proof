"""Writes ``leaf_v1.json``, the frozen vectors of the L01 leaf format (ADR-0009).

It computes the outputs from the ADR formulas with ``hashlib``, ``hmac`` and ``canonical_bytes``
only, never ``ledgerproof.ingestion``, so the module is not checked against itself. The file is
frozen: the script refuses to overwrite it, and the test pins its SHA-256. A change to its contents
needs a new format version and ``leaf_v2.json``.

Run: ``uv run --frozen python services/ingestion/tests/vectors/make_leaf_v1.py``
"""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

from ledgerproof.core.canonical import canonical_bytes

OUTPUT = Path(__file__).with_name("leaf_v1.json")
MAX_POSITION = 2**53 - 1

# Synthetic inputs. K_batch is a counting pattern, not a key that was ever used.
K_BATCH = bytes(range(32))
SCHEMA = "sha256:" + "ab" * 32

SCOPE: dict[str, str | int] = {
    "tenant": "tenant-a",
    "entity": "entity-1",
    "source": "sim_gl",
    "ledger": "GL",
    "object": "journal_line",
    "period": "2026-11",
    "close_epoch": 1,
    "cut_kind": "snapshot",
    "cut_value": "00000003-0000001B-1",
}
SCOPES: tuple[dict[str, str | int], ...] = (
    SCOPE,
    {**SCOPE, "ledger": "SUBLEDGER"},
    {**SCOPE, "tenant": 'bank "\u00dc"\n', "close_epoch": MAX_POSITION, "cut_value": ""},
)

# (position, native key, original bytes)
RECORDS = (
    (0, b"\x01\x00\x00\x00\x011", b"\x00\x00\x00\x08\x00\x01\x01\x00\x00\x00\x011"),
    (1, b"", b""),
    (MAX_POSITION, bytes(range(256)), b" trailing space \r\n\xff"),
)


def _mac(key: bytes, message: bytes) -> bytes:
    return hmac.new(key, message, hashlib.sha256).digest()


def _batch(scope: dict[str, str | int]) -> dict[str, object]:
    names = ("tenant", "entity", "source", "ledger", "object", "period", "close_epoch")
    preimage = {name: scope[name] for name in names}
    preimage["t"] = "lp/l01/batch/1"
    body = {**preimage, "cut": {"kind": scope["cut_kind"], "value": scope["cut_value"]}}
    key = hashlib.sha256(canonical_bytes(body)).digest()
    return {
        "scope": scope,
        "batch_key": key.hex(),
        "batch_salt_message": (b"lp/l01/batch-salt/1" + key).hex(),
    }


def _record(position: int, native_key: bytes, raw: bytes) -> dict[str, object]:
    salt = _mac(K_BATCH, b"lp/l01/salt/1" + position.to_bytes(8, "big"))
    entry = canonical_bytes(
        {
            "t": "lp/l01/leaf/1",
            "pos": position,
            "key": _mac(salt, b"lp/l01/key/1" + native_key).hex(),
            "schema": SCHEMA,
            "commitment": _mac(salt, b"lp/l01/rec/1" + raw).hex(),
        }
    )
    return {
        "pos": position,
        "native_key": native_key.hex(),
        "raw": raw.hex(),
        "salt": salt.hex(),
        "entry": entry.decode("ascii"),
        "leaf_hash": hashlib.sha256(b"\x00" + entry).hexdigest(),
    }


def _entry_by_hand() -> str:
    """The first entry built from a template, keys in sorted order, without ``canonical_bytes``."""
    position, native_key, raw = RECORDS[0]
    salt = _mac(K_BATCH, b"lp/l01/salt/1" + b"\x00" * 8)
    commitment = _mac(salt, b"lp/l01/rec/1" + raw).hex()
    key = _mac(salt, b"lp/l01/key/1" + native_key).hex()
    return (
        f'{{"commitment":"{commitment}","key":"{key}","pos":{position},'
        f'"schema":"{SCHEMA}","t":"lp/l01/leaf/1"}}'
    )


def main() -> None:
    document = {
        "format": "lp/l01/leaf/1",
        "made_by": "services/ingestion/tests/vectors/make_leaf_v1.py",
        "k_batch": K_BATCH.hex(),
        "schema": SCHEMA,
        "batches": [_batch(scope) for scope in SCOPES],
        "records": [_record(*record) for record in RECORDS],
        "first_entry_by_hand": _entry_by_hand(),
    }
    with OUTPUT.open("xb") as output:  # "x": never overwrite a frozen file
        output.write((json.dumps(document, indent=1) + "\n").encode("ascii"))


if __name__ == "__main__":
    main()
