# kms

Customer-managed keys. Owner: the deployment layer. L00: interface only, never applied.

- **Data key** (symmetric): encryption at rest for `postgres` and `object-store`.
- **Audit anchor signing key** (asymmetric): signs the daily per-tenant hash-chain head
  (C-3), so a DBA rewriting the whole audit chain is detectable. The private half never
  leaves the KMS. It is not rotated in place: a new key is a new key id, and each anchor
  records the key id that signed it. First consumer: L01+.

| Variable | Type | Default | Rule |
|---|---|---|---|
| `data_key_alias` | string | (required) | 3–63 chars, lowercase letters, digits, hyphens; starts with a letter |
| `audit_anchor_signing_key_spec` | string | `"ECC_NIST_P256"` | `ECC_NIST_P256` or `ECC_NIST_P384` |
| `rotation_enabled` | bool | `true` | yearly automatic rotation of the data key |

Planned outputs: `data_key_id`, `audit_anchor_signing_key_id`, `audit_anchor_public_key_pem`.
