# Module: kms (customer-managed keys).
# - Data key: encryption at rest for postgres and object-store.
# - Audit anchor signing key: signs the daily per-tenant hash-chain head (C-3), so that a
#   DBA rewriting the whole audit chain is detectable. Asymmetric; the private half never
#   leaves the KMS.
# Owner: the deployment layer (not yet scheduled); the cloud provider is chosen in its own ADR.
# First consumer: L01+ (audit_hash_chain daily anchor).
# L00 scope: the typed, validated interface only. No resources, no provider, never applied.
