# ADR-0010: Layer 01 append-only storage and the audit chain

- **Status:** Accepted (L01, 2026-12-23)
- **Deciders:** project owner (design and plan approval), principal engineer
- **Plan:** [L01-plan](../plans/L01-plan.md), Tasks 5 and 6; [design](../layer-01/design.md), section 5

## Context

I-3 says rows are never updated in place. I-5 chains every raw blob, decision and trace in
`audit_hash_chain`, append-only and enforced by the database. `services/lineage` was to own that
table, but Layer 01 writes the first blobs, before any lineage code exists.

## Options

**Versioning a row**

1. Close the old version by updating its `system_time` upper bound. Rejected: the application role
   would need `UPDATE`, and with that grant it could also rewrite history.
2. **Insert only, and derive when each version ended.** Chosen.

**Who creates `audit_hash_chain`**

1. Wait for the lineage service. Rejected: raw blobs would be captured outside the chain.
2. A separate chain for Layer 01, merged later. Rejected: two chains per tenant, and a merge would
   rewrite hashes.
3. **Layer 01 creates the one table.** Chosen.

## Decision

- Every table in the `ingest` schema has `tenant_id`, `legal_entity`, valid time and system time.
  Row-level security is forced. The application role can only `INSERT` and `SELECT`.
- A state change is a new row. A view derives when each version ended, so "close the old range"
  (I-3) is a derived value and never a write. Reads take `as_of_valid` and `as_of_system`.
- Layer 01 creates `audit_hash_chain` with the I-5 formula, one chain per tenant. Appends go
  through a `SECURITY DEFINER` function that takes the per-tenant advisory lock (C-3), reads the
  last hash and inserts. Direct inserts are revoked.
- Every blob, manifest, decision and vault read gets a chain row. Individual records are covered
  by their batch's Merkle root ([ADR-0009](0009-l01-proof-format.md)), not one chain row each.
- Original objects are written once, under a retention lock and with `If-None-Match: *`, because a
  lock alone still allows a new version under the same key. Task 6 tested how far the
  local MinIO build enforces both; see Consequences.

## Consequences

- Current-state reads go through views.
- Two tables are exceptions to "every table has `tenant_id`": `ingest.legal_transition` (the
  run state machine) and `ingest.schema_migration` (the applied migration files). That rule
  protects tenant data, and these hold none: they are the same for every tenant, so a copy per
  tenant could only drift. Row-level security is still forced on them, with a read-all policy,
  and the application role may only `SELECT`: with `INSERT` it could add a legal transition.
- A database owner can still rewrite a whole chain. The signed daily anchor, stored separately,
  is what exposes that (C-3).
- The lineage service, when it arrives, appends to this table and does not create another.
- No production bucket is locked until the bank settles retention periods and legal holds.
- **Known gap (R33, accepted by the owner for local and CI only).** The local MinIO lets
  `lpi-app` shorten or remove a `GOVERNANCE` lock through `PutObjectRetention` with the bypass
  header, although it lacks `s3:BypassGovernanceRetention`; an explicit `Deny` did not help.
- Write-once depends on the client sending `If-None-Match`: a plain PUT adds a newer version,
  while the original stays locked.
- Readers therefore name the version that was landed (on a re-landing, the first one). Two
  tests in `test_ing_objects.py` pin the gap:
  `test_known_gap_minio_lets_the_application_lift_a_lock_with_the_bypass_header` and
  `test_a_later_plain_put_does_not_change_what_is_read`.
- Before any production use, a test against real S3 must show that the application can neither
  shorten nor lift a lock, and that a plain PUT without `If-None-Match` cannot add a version
  (for example by a bucket policy on the `s3:if-none-match` condition key, not yet tried).
  Production also needs `s3:ListBucketVersions` to find a first version; MinIO allows that
  listing under `s3:ListBucket`.
