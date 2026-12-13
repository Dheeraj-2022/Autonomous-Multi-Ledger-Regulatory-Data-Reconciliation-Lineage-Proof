# object-store

Write-once-read-many buckets for raw source blobs and evidence (I-5): every object is
versioned and under object-lock retention, encrypted with a customer-managed key. First
consumer: L01+ ingestion. Owner: the deployment layer. L00: interface only, never applied.
Local and CI use MinIO with object lock instead (ADR-0004).

| Variable | Type | Default | Rule |
|---|---|---|---|
| `buckets` | set(string) | (required) | at least one; 3–63 lowercase letters, digits, dots, hyphens |
| `versioning` | bool | `true` | cannot be `false` while `object_lock_enabled` is `true` |
| `object_lock_enabled` | bool | `true` | WORM retention on every bucket |
| `retention_days` | number | (required) | whole number ≥ 1; a compliance decision, so no default |
| `kms_key_id` | string | (required) | non-empty |

Planned outputs: `bucket_ids`.
