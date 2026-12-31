# ADR-0009: Layer 01 proof format

- **Status:** Accepted (L01, 2026-12-23)
- **Deciders:** project owner (plan approval), principal engineer
- **Plan:** [L01-plan](../plans/L01-plan.md), section 4; [design](../layer-01/design.md), section 3

## Context

An auditor must be able to take one sealed record and an exported proof, offline and years later,
and confirm where it came from and that it has not changed. The bytes that are committed to cannot
change once a snapshot is signed, so the format is hard to reverse.

## Options for the Merkle leaf

1. **A binary leaf.** It would more than halve the Python cost of the record core: 31 against 71
   microseconds per 200-byte record (measured on Python 3.12.13, i5-11320H). It adds a second
   hash form, with its own encoding rules, vectors and verifier code.
2. **A canonical JSON leaf.** Chosen. There is one hash form everywhere:
   `ledgerproof.core.canonical.canonical_bytes()` (`lp-c14n/1`,
   [ADR-0003](0003-canonical-json.md)). An auditor who can check one Ledgerproof hash can check
   them all. The cost is speed, which [ADR-0008](0008-l01-language-split.md) addresses.

## Decision

### Amount

`{"unscaled": "-110", "scale": 2, "currency": "INR"}` with `|unscaled| < 10^38` and
`0 <= scale <= 38`. The scale is its own field, so `1.10` stays distinct from `1.1` without any
change to `lp-c14n/1`. Parquet holds `DECIMAL(38,0)` plus a scale column, never a wider decimal.

For a SQL source, `scale` is the column's declared scale, or 0 if that is negative. If none is
declared, it is the number of decimals returned.

### `raw-frame/1` (SQL records)

SQL drivers do not expose wire bytes, so the original bytes of a record are its column values
exactly as the driver returned them, framed before any decoding: `u32be body length`,
`u16be column count`, then one entry per column: `0x00` null, `0x01` + `u32be length` + bytes for
a value, `0x02` missing. For files, the original bytes are the bytes as received.

### Commitments

`||` is concatenation; integers inside a concatenation are `u64be`. Every HMAC is HMAC-SHA256.

```
batch_key  = SHA256(canonical_bytes({"t":"lp/l01/batch/1", tenant, entity, source, ledger, object, period, close_epoch, cut{kind,value}}))
K_batch    = KMS.mac("lp/l01/batch-salt/1" || batch_key)
salt_i     = HMAC(K_batch, "lp/l01/salt/1" || i)
commitment = HMAC(salt_i, "lp/l01/rec/1" || original_bytes)
key_commit = HMAC(salt_i, "lp/l01/key/1" || native_key)
entry_i    = canonical_bytes({"t":"lp/l01/leaf/1","pos":i,"key":hex(key_commit),"schema":fingerprint,"commitment":hex(commitment)})
leaf_i     = SHA256(0x00 || entry_i)      node = SHA256(0x01 || left || right)      empty root = SHA256("")
signature  = ECDSA-P256-SHA256("lp/l01/manifest/1\n" || canonical_bytes(manifest))
```

Tree shape and inclusion proofs follow RFC 9162 sections 2.1.1 and 2.1.3. The salt is derived per
record, so an exported proof opens one record and leaves its neighbours unguessable.

The exact inputs:

- **Batch key.** `tenant`, `entity`, `source`, `ledger`, `object` and `period` are strings,
  `close_epoch` is an integer from 1 to `2^53-1`, and `cut` is the object `{"kind", "value"}` of two
  strings. The ledger is in the key because a run is per ledger: two ledgers read from one table at
  one cut must not share keys, salts or paths. The strength of the cut is a manifest fact, not part
  of the key. `batch_key` is the raw 32-byte digest.
- **Positions** start at 0 and equal the Merkle leaf index, `0 <= i <= 2^53-1`: `pos` is a JSON
  integer in the leaf entry, so it has the `lp-c14n/1` integer limit.
- **Lengths.** `batch_key`, `K_batch` and `salt_i` are exactly 32 bytes.
- **Fingerprint.** `sha256:` followed by 64 lowercase hex characters. `hex(...)` is lowercase.
- **Native key.** The `raw-frame/1` column entries of the key columns, concatenated in contract key
  order, without the frame's body length and column count.
- **Tree functions.** The root function takes the entries `entry_i` and applies the leaf prefix
  itself. The inclusion path and its check take the leaf hashes `leaf_i`.
- **Tree size.** An inclusion path does not prove the size of the tree: the same path fits many
  sizes, every size that keeps the leaf's left/right pattern (leaf 0 of a 5-leaf tree verifies with
  any size from 5 to 8, leaf 0 of 100 with 65 to 128). A verifier takes the size and the root from
  the signed manifest (`record_count`, `merkle_root`), never from a bundle.

Frozen vectors: `services/ingestion/tests/vectors/leaf_v1.json`.

Capture time, identity, attempt and software versions are signed in the manifest but are not in
the leaf, so a resumed run yields the same root as an uninterrupted one. The cut is part of the
batch key: two runs are comparable only when pinned to the same cut.

### Record envelope

Each typed Parquet row carries `_lp_pos`, `_lp_native_key`, `_lp_chunk`, `_lp_offset`,
`_lp_length` and `_lp_commitment`. Facts shared by a whole batch are in the manifest. A field is
located by the record's offset plus its position in the schema contract.

### Manifest, bundle and checker

- `snapshot-manifest.v1`: `tenant_id, legal_entity, source_id, ledger, period, close_epoch,
  snapshot_version, supersedes, prev_manifest_sha256, cut{kind,value,strength}, status,
  acting_identity{kind,subject}, capture{from,to}, software{connector,decoder,record_core},
  batches[], release, signing_key{id,class}`. Each batch has `object, batch_key,
  contract_version, schema_fingerprint, record_count, merkle_root, capture_log_sha256,
  typed{decoder_version, logical_sha256}, completeness, control_totals[], quarantined`.
  `signing_key.class` is `kms` or `dev-key`.
- `proof-bundle.v1`: manifest, signature, public key, schema contract, and for one record
  `object, pos, salt, native_key, original_bytes, path[]`.
- `lpi-verify` exit codes: `0` verified, `1` failed (names the batch), `2` key not trusted or bad
  usage. The auditor supplies the trusted key fingerprint separately; the key inside a bundle is
  never trusted by itself.
- `ledgerproof.ingestion.proof` imports no other `ledgerproof` package but `ledgerproof.core`
  (import contract `l01-verify-standalone`).

### Audit chain

`row_hash = SHA256(prev_hash_hex || canonical_payload || created_at_iso)`, one chain per tenant,
the first `prev_hash_hex` is 64 zeros. Payloads carry `"t":"lp/audit/<kind>/1"`.

## Consequences

- Any change to these bytes needs a new version tag (`.../2`) and a verifier that still reads `/1`.
- The proof shows that data is unchanged since capture. It cannot show that the source was right,
  and a signature does not independently prove the time.
- Manifests signed with a development key are marked `dev-key`.

## Amendment, 2026-12-31: a batch and its close

A batch is a whole source object at the cut, not the rows of one close. The final review of
Phase 1 found that nothing then tied a manifest to the close it names: a run for an open, unknown
or mistyped period sealed as `COMPLETE`. Two checks close that gap. No signed byte changes, so the
version tags stay at `/1`.

- **At the cut.** Before the run is `PINNED`, the source must say that this entity, ledger and
  period is closed at the run's epoch, read at the same cut as the records. Otherwise the run fails
  with `CLOSE_NOT_CONFIRMED`. The answer is in the audit chain (`lp/audit/pin/1`, `close`).
- **At the verifier.** `lpi-verify record` compares the record's own entity, ledger and period
  bytes with the manifest's, and fails with `RECORD_NOT_IN_CLOSE` when they differ.

The alternative was to read only the close's rows. It would give each close a smaller batch, but
the source's control totals and the completeness check cover whole objects, and a row filed under
the wrong period would then be missing from every capture instead of visible in all of them.
