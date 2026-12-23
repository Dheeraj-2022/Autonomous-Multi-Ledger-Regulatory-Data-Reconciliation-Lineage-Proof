# services/ingestion

Layer 01: source connectivity and trusted ingestion. It captures each ledger close at one declared cut, keeps the original bytes encrypted and write-once, proves completeness against the source's own totals and seals a signed Merkle manifest (I-3, I-5). The canonical ledger model is Layer 02. See the [design](../../docs/layer-01/design.md) and ADR-0008 to ADR-0010.

Drivers are confined by import contracts: source drivers to `connectors/`, `boto3` to `store/`, `psycopg` to those two. `proof/` imports no other `ledgerproof` code but `libs/core`, and nothing here imports a model SDK.

**Status:** package skeleton and guards only; Layer 01 Phase 1 is being built.
