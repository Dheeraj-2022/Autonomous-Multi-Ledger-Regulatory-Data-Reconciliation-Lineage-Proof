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

`||` is concatenation; integers are `u64be`.

```
batch_key  = SHA256(canonical_bytes({"t":"lp/l01/batch/1", tenant, entity, source, object, period, close_epoch, cut}))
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
