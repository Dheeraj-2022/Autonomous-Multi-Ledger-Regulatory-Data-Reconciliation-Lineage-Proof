# Contract: `proof-bundle.v1` and `lpi-verify`

A proof bundle lets an auditor confirm one sealed record's origin and integrity. They need only
the bundle, the `lpi-verify` command, and the fingerprint of the key they trust. They need no
platform, database or network. The formats come from
[ADR-0009](../adr/0009-l01-proof-format.md). The schema is
[`proof-bundle.v1.schema.json`](../../config/schemas/proof-bundle.v1.schema.json). The code is in
`ledgerproof.ingestion.proof`, which imports no other Layer 01 code (import contract
`l01-verify-standalone`).

## 1. The bundle

`{"t":"lp/l01/proof-bundle/1","signed","contract","record"}`, as canonical JSON. Byte strings
are lowercase hex.

| Field | Meaning |
|---|---|
| `signed` | The signed manifest envelope of the snapshot ([snapshot-manifest.v1](snapshot-manifest.v1.md), section 6). |
| `contract` | The schema contract exactly as fingerprinted: `"sha256:" + SHA256(canonical_bytes(contract))` must equal the batch's `schema_fingerprint`. |
| `record.object`, `record.pos` | The record's object and its position, which is also its Merkle leaf index. |
| `record.salt` | This record's salt `HMAC(K_batch, "lp/l01/salt/1" \|\| pos)`. No other salt, and not `K_batch`, is in the bundle. |
| `record.native_key`, `record.original_bytes` | The record's native key and its `raw-frame/1` bytes. |
| `record.path[]` | The record's inclusion path (RFC 9162 section 2.1.3). |

The bundle holds this record's own values and nothing about any other record. A sibling hash
covers HMAC commitments whose salts stay with the platform. A bundle is therefore as sensitive
as the record itself: export it only to someone entitled to see that record.

## 2. `lpi-verify record BUNDLE --trust-key SHA256 [--allow-dev-key] [--field NAME]`

The checks run in this order:

1. The envelope's public key has the trusted fingerprint. Otherwise `KEY_NOT_TRUSTED`.
2. A `dev-key` manifest needs `--allow-dev-key`. Otherwise `DEV_KEY_REFUSED`.
3. The signature verifies.
4. The manifest has exactly one batch for `record.object`.
5. The contract has the batch's fingerprint.
6. `original_bytes` is one well-formed `raw-frame/1` record with the contract's column count.
7. Its key columns' entries are `native_key`.
8. The leaf `SHA256(0x00 || entry)` is included at `pos`, for the manifest's `record_count` and
   `merkle_root`. The entry is the canonical leaf entry of ADR-0009, built from the salt, the
   position, the key, the fingerprint and the bytes.
9. The record belongs to the manifest's close: the bytes of the contract's `entity`, `ledger` and
   `period` columns are the manifest's `legal_entity`, `ledger` and `period`. Otherwise
   `RECORD_NOT_IN_CLOSE`. A batch may hold records of other closes.

On success, the report names the source, the close, the cut, the capture window, the acting
identity, the signing key, the record, and each field's location in `original_bytes`: its
`state` (`value`, `null` or `missing`), `offset` and `length`. It never prints a value. Applying
a field's offset and length to the bundle's bytes gives that field's original bytes.

## 3. `lpi-verify batch MANIFEST --landing DIR --trust-key SHA256 [--allow-dev-key]`

This mode checks the key and the signature, as in steps 1–3 above. Then, for each batch, it
reads `DIR/logs/<capture_log_sha256>.json`, checks that log's hash and its agreement with the
batch, and checks the SHA-256 and length of every object it lists under `DIR/objects/`. An
object key must be a relative path of plain segments inside its batch's own folder.

## 4. Output and exit codes

The output is one line of canonical JSON on stdout.

| Code | `verdict` | When |
|---|---|---|
| 0 | `VERIFIED` | Every check passed. A `dev-key` report carries a `warning`. |
| 1 | `FAILED` | A check failed. `reason` says which, and `batch{object,batch_key}` names the batch when the failure belongs to one. |
| 2 | `REFUSED` | `KEY_NOT_TRUSTED`, `DEV_KEY_REFUSED`, `BAD_FINGERPRINT`, `UNREADABLE` or `UNKNOWN_FIELD`; argparse also exits 2 on bad usage. |

The proof shows that data is unchanged since capture. It cannot show that the source was right,
and a signature alone does not prove the time.
