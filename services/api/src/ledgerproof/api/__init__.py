"""L00 read-only inspection API over the golden sandbox artifacts (ADR-0006).

It serves docs/STATUS.md, the local gate log, committed configs, golden set v1 and the local
chaos datasets as typed, provenance-labelled JSON. It writes nothing and runs nothing, and it
exposes no production capability: no ingestion, reconciliation, policy, approvals or write-back.
"""
