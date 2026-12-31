# Contract: `snapshot-manifest.v1`, the signed manifest of a sealed snapshot

When Layer 01 seals a capture, it writes one manifest per snapshot. The manifest states what
was captured, from where, at which cut, by whom, with which software, and what each batch
proves. A KMS key signs it, and it is chained to the previous manifest sealed for the same tenant,
legal entity and source. The formats come from
[ADR-0009](../adr/0009-l01-proof-format.md). The schema is
[`snapshot-manifest.v1.schema.json`](../../config/schemas/snapshot-manifest.v1.schema.json). The
code is `ledgerproof.ingestion.proof.manifest`.

## 1. Bytes, hash and signature

- `manifest_bytes = canonical_bytes(manifest)` (RFC 8785, `lp-c14n/1`), with the field names as
  written below, including `from`, `to` and `class`.
- `manifest_sha256 = SHA256(manifest_bytes)`, as lowercase hex.
- `signature = ECDSA-P256-SHA256("lp/l01/manifest/1\n" || manifest_bytes)`, DER encoded.
- The key's fingerprint is `SHA256` of its DER SubjectPublicKeyInfo. An auditor gets the
  fingerprint separately. A key that only travels inside a document is never trusted.

## 2. Fields

| Field | Meaning |
|---|---|
| `tenant_id`, `legal_entity`, `source_id`, `ledger`, `period`, `close_epoch` | The close that was captured. The source, asked at the cut, said it is closed at `close_epoch`; a run it does not confirm fails with `CLOSE_NOT_CONFIRMED` before a record is read. |
| `snapshot_version`, `supersedes` | Version 1, 2, ... of this close. `supersedes` is the version this one replaces, or null. |
| `prev_manifest_sha256` | The last manifest sealed for this tenant, entity and source, or null for the first. Each manifest has at most one successor; a database index enforces it. |
| `cut{kind,value,strength}` | The one cut the run read at. `strength` is `SNAPSHOT`, `QUIESCED` or `HIGH_WATER`. |
| `status` | `COMPLETE`. Phase 1 seals nothing else. |
| `acting_identity{kind,subject}` | `user` or `workload`, and who that is. |
| `capture{from,to}` | When the cut was recorded, and when the last batch was proved. UTC, microseconds, `Z`. |
| `software{connector,decoder,record_core}` | Their versions, for example `postgresql/1` and `python-reference/1`. |
| `batches[]` | One per object; see section 3. |
| `release` | Who released a held snapshot, and why. Always null in Phase 1. |
| `signing_key{id,class}` | `class` is `kms`, or `dev-key` for a local development key. `lpi-verify` refuses a `dev-key` manifest unless it is given `--allow-dev-key`. |

## 3. A batch

A batch is a whole source object read at the cut, so it may hold records of other closes. They
are committed like the rest, and `control_totals` names every entity, ledger and period the
source gave a figure for. The manifest makes its statement about the close in section 2 only:
`lpi-verify record` refuses a record of any other close (`RECORD_NOT_IN_CLOSE`).

| Field | Meaning |
|---|---|
| `object`, `batch_key` | The source object and its batch key (ADR-0009). |
| `contract_version`, `schema_fingerprint` | The schema contract the records were framed and committed under. |
| `record_count`, `merkle_root` | The size and root of the batch's Merkle tree (RFC 9162). A verifier takes both from here, never from a bundle. |
| `capture_log_sha256` | SHA-256 of the batch's capture log (section 4). |
| `typed{decoder_version, logical_sha256}` | The decoder that made the typed Parquet, and a digest of its rows (section 5). |
| `completeness` | The batch's verdict: `COMPLETE` in Phase 1. |
| `control_totals[]` | The source's own figures, as stated. `unscaled` is a decimal integer string. `legal_entity`, `ledger` and `period` are the source's own names: any script, 0 to 256 characters, no control character and none that hides or reorders text. A figure that does not fit this table (or a currency that is not three capital letters, or a scale above 38) fails the run with `TOTAL_NOT_SIGNABLE` when it is read. |
| `quarantined` | Chunks quarantined: 0 in Phase 1. |

## 4. The capture log

A capture log is the canonical JSON
`{"t":"lp/l01/capture-log/1","batch_key","record_count","objects":[...]}`. It has one entry per
object the batch stored: `{"role":"chunk"|"typed","seq","key","version_id","sha256","length"}`.
`sha256` and `length` are those of the stored bytes. Chunks are AES-256-GCM sealed, so the
digests reveal nothing about the values. The log is stored at `<batch folder>/capture-log`.
`lpi-verify batch` reads an exported landing zone laid out as `logs/<capture_log_sha256>.json`
and `objects/<key>`. A changed byte in any object or log fails that batch, and the output names
it (AT-5).

## 5. The logical digest of the typed form

`logical_sha256` covers the typed rows, not their Parquet bytes. The rows are taken in `_lp_pos`
order. The digest starts with the canonical JSON of `[[column, type], ...]`; a list type is
written `list<value type>`, because Parquet renames a list's child field. Then comes one line
per row: the canonical JSON of the row, each value as text (bytes as hex, dates as ISO 8601,
null as null). Every line ends with `\n`. No rows gives `SHA256("")`. Rebuilding the typed form
from the original bytes with the recorded decoder gives the same digest (AT-15).

## 6. Storage and sealing

The signed envelope is
`{"t":"lp/l01/signed-manifest/1","manifest","signature","public_key"}`, with both byte strings as
hex. It is stored write-once at `<tenant>/<entity>/<source>/manifests/<manifest_sha256>`
*before* the seal's transaction. That transaction writes the snapshot row, the manifest's
location, each batch's capture log, the audit entry (`lp/audit/seal/1`) and the `SEALED` run
event. If the transaction fails, the stored manifest is left unreferenced, and there is never a
sealed row without its manifest.
