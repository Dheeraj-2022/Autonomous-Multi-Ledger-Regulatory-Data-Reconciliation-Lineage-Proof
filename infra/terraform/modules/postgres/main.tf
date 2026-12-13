# Module: postgres (managed PostgreSQL for the ledger, lineage and audit-chain stores).
# Owner: the deployment layer (not yet scheduled); the cloud provider is chosen in its own ADR.
# First consumer: L01+ (canonical ledger rows, audit_hash_chain).
# L00 scope: the typed, validated interface only. No resources, no provider, never applied.
