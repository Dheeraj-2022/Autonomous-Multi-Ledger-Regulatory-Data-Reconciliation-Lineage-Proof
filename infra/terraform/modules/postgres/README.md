# postgres

Managed PostgreSQL for canonical ledger rows, lineage and the per-tenant audit hash chain
(first consumer: L01+). Owner: the deployment layer. L00: interface only, never applied.

| Variable | Type | Default | Rule |
|---|---|---|---|
| `engine_version` | string | `"16"` | major version 16–19 (16 matches the local stack) |
| `instance_class` | string | (required) | non-empty, provider-specific size |
| `storage_gb` | number | (required) | whole number ≥ 20 |
| `multi_az` | bool | `true` | synchronous standby in a second zone |
| `backup_retention_days` | number | `35` | whole number ≥ 7 |
| `kms_key_id` | string | (required) | non-empty; there is no unencrypted option |

Planned outputs: `endpoint`, `port`, `database_secret_ref` (a reference to the secret,
never the secret itself).
