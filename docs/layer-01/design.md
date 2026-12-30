# Layer 01 design: source connectivity and trusted ingestion

**Status:** approved 2026-12-23, then amended the same day (section 4: Python, with Rust only where it is proven faster). Nothing is built. Conflicts with the project constitution, open questions, defaults and sources are in [decisions-and-questions.md](decisions-and-questions.md); "Q1" to "Q6" refer to it.

**Goal.** Capture each ledger close from its source as of one declared cut, without changing a value. Prove where every field came from and that nothing was missed. Hand Layer 02 a sealed, signed, masked snapshot.

**Invariants touched.** I-1 exact math. I-3 versioned, never overwritten. I-4 durable runs. I-5 audit chain. I-2 holds because no model runs in this layer.

## 1. Components and trust boundaries

```
BANK SOURCES            LAYER 01: bank VPC, egress denied by default
(read-only grants)      +--------------------------------------------------------------+
Oracle  Db2  SAP        | connector host --TB2--> orchestrator ---> lander ---> VAULT  |
Snowflake  files --TB1--> one process per run,    Temporal worker,  hash,      original|
SharePoint  mail        | native drivers,         close detectors,  encrypt    + typed |
                        | one source credential   outbox                         |     |
                        |                                                       TB3    |
                        | Postgres (RLS)   KMS   secrets vault                   v     |
                        | ingest API <--- OIDC    prove, seal, mask <--- sandboxed     |
                        |                                |               decoder       |
                        +--------------------------------+-----------------------------+
                                                         +--TB4--> LAYER 02: published data, events, read API
                                                         +--TB5--> auditor: proof bundle, lpi-verify, offline
```

| Boundary | What is not trusted | Control |
|---|---|---|
| TB1 source to host | Source content, driver behaviour | Read-only grants, checked at startup; one egress allowlist per source; time, size and cost limits |
| TB2 host to orchestrator | A crashed or compromised driver process | Length-checked frames over a local pipe. The host holds one short-lived source credential and has no access to Postgres, KMS or the vault |
| TB3 vault to decoder | Hostile files (copybooks, archives, mail) | Decoder is a child process with no network, credentials or keys; it takes bytes in and returns typed rows or a reason code |
| TB4 Layer 01 to consumers | Any other tenant, any unmasked need | Masked data only, separate bucket and KMS key, tenant and legal entity in every key, path, query and token |
| TB5 bundle to auditor | The bundle itself, including the key inside it | The auditor supplies the trusted key fingerprint separately. Without it, `lpi-verify` reports "key not trusted", never "verified" |

## 2. Data flow

A **run** is one close epoch of one source, legal entity, ledger and period. A **batch** is one source object captured in that run. A **snapshot** is the signed set of a run's batches.

1. **Detect.** Native event, status poll, file arrival or manual trigger becomes `LedgerCloseDetected`. A signal joins the current epoch unless it carries reopen evidence: an observed reopen, a newer source close stamp, or an operator's explicit re-close with a reason. A unique key makes 100 duplicate signals one run.
2. **Pin** one cut and the contract versions for the whole run. Fetch control totals in a separate session with separate queries.
3. **Extract** partitions in native-key order as fixed-size chunks. Each chunk is checkpointed only after it is durable.
4. **Land** original bytes: hash, encrypt, then write once under retention lock.
5. **Decode** to typed rows and check the schema contract. Bad records go to quarantine with a reason code and their original bytes.
6. **Prove.** Compare captured counts, debits, credits, balances and document ranges with the source's own totals. The result is `COMPLETE`, `INCOMPLETE` or `UNPROVABLE`.
7. **Seal** if `COMPLETE`; otherwise hold for a named person and a reason. Build the Merkle root, sign the manifest and link it to that source's previous manifest.
8. **Publish** masked Parquet and the document index, and write `SnapshotSealed` to the outbox in the same transaction as the seal.

Run states: `DETECTED > PINNED > EXTRACTING > LANDED > DECODED > PROVED > SEALED > PUBLISHED`, plus `PROVED > HELD > SEALED` on release. Any state before `SEALED` can go to `FAILED` and resume where it stopped, or to `ABANDONED` if its cut is lost. Temporal drives the work. Postgres holds the authoritative state and rejects illegal transitions.

## 3. Choices that carry the guarantees

- **Amounts.** `{unscaled, scale, currency}`, up to 38 significant digits, stored as `DECIMAL(38,0)` plus a scale column, so `1.10` stays distinct from `1.1`. Larger values are quarantined. Wider Parquet decimals are banned because DuckDB, which Layers 02 and 03 use, silently reads them as `DOUBLE` (tested on the pinned 2.0.1). Sums are exact, and overflow is an error.
- **Original bytes.** For files and HTTP, the bytes as received. SQL drivers do not expose wire bytes, so there it means the column values exactly as the driver returned them, framed in a documented format before any decoding.
- **Merkle leaf.** RFC 9162 tree, SHA-256, with domain tags. A leaf commits to position, native key, schema fingerprint and `HMAC(record_salt, original bytes)`. The salt is derived per record from a KMS-held key, so an exported proof opens one record and leaves its neighbours unguessable.
- **Resume gives the same root.** Capture time, identity, attempt and software versions are signed in the manifest but kept out of the leaf. A resumed run therefore yields the same root as an uninterrupted one.
- **Cut strength** is recorded: `SNAPSHOT` (SCN, time travel, consistent unload), `QUIESCED` (the source's totals were equal before and after extraction) or `HIGH_WATER`.
- **Independence of totals** is recorded: `LEDGER_BALANCE` (the source's own balances), `FILE_TRAILER`, or `SOURCE_AGGREGATE` (the source engine's own sum of the same rows). The last catches lost rows but not a wrong filter (Q3).
- **Identity.** A run records exactly one acting identity, a user or a workload. No code path switches between them. Sources that cannot accept a user token refuse user-started runs (Q2).

## 4. Module layout and languages

The owner's condition is to use Rust only where it helps and runs faster than Python. So Layer 01 is Python, except the record core: the per-record decoding, commitment and hashing. That is pure CPU work and costs 71 microseconds per record in Python here. Everything else mostly waits on databases and storage, and the vendors publish their own Python drivers. A Python version of the record core is written first. Rust replaces it only after beating it in a benchmark with identical output.

| Component | Python location | Responsibility |
|---|---|---|
| `lpi-types` | `ingestion/types.py`, `states.py` | Newtypes, `Amount`, typed errors, run states and legal transitions |
| `lpi-proof`, `lpi-verify` | `ingestion/proof/` | Commitments, Merkle tree, manifest, signatures; the offline checker imports nothing else from this layer |
| `lpi-contract` | `ingestion/contract/` | Schema contracts, drift rules, profile checks, PII classes |
| `lpi-decode` | `ingestion/decode/` (a Rust candidate was measured in Task 12 and not kept: ADR-0008) | Copybook, packed and zoned decimal, EBCDIC, delimited; the sandboxed decoder |
| `lpi-connector`, `lpi-conformance`, `lpi-host` | `ingestion/connector/` | `SourceConnector` protocol, source limits, shared test suite, isolated driver process |
| `lpi-conn-*` | `ingestion/connectors/` | PostgreSQL (Phase 1), Oracle, file, Snowflake, Fusion, SAP, Db2, Graph |
| `lpi-store` | `ingestion/store/` | Interfaces and adapters: metadata, objects, KMS, secrets, event bus, identity |
| `lpi-capture` | `ingestion/capture/` | Cuts, chunks, totals, sealing, masking, replay, change detection |
| `lpi-orchestrator` | `services/workflows`, `ingestion/activities.py` | Temporal workflow, its activities, close detectors, outbox |
| `lpi-api` | `ingestion/api/` | FastAPI handoff and readiness API |
| `lpi-sim` | `libs/testing/.../bank_simulator/` | Bank simulator with injectable faults |

Command names use the prefix `lpi-` because L00 already ships `lp-api` and `lp-verify`. The Layer 02 contract suite is `services/ingestion/contract-suite/`: JSON Schemas, sample snapshots and pytest, with no Layer 01 code.

## 5. Storage schema

**Postgres, schema `ingest`.** Every table has `tenant_id`, `legal_entity`, valid time and system time. Row-level security is forced, and the application role can only `INSERT` and `SELECT`. State changes are new rows, never updates; a view derives when each version ended.

| Tables | Key rule |
|---|---|
| `source`, `source_object`, `schema_contract` | Contract is unique per object and version; stores fingerprint and PII classes |
| `close_signal`, `close_epoch` | Unique (source, entity, ledger, period, epoch) |
| `run`, `run_event` | Unique (run, sequence); a trigger rejects illegal transitions |
| `batch`, `chunk` | Chunk key = hash(batch key, partition, content hash) |
| `control_total`, `completeness_verdict`, `release_decision` | Totals carry cut and independence; a release needs a person and a reason |
| `snapshot` | Unique (epoch, version); previous manifest hash; superseded snapshot |
| `quarantine_item`, `replay` | Reason code, vault pointer, contract version used for the replay |
| `document`, `document_location` | One document per content hash; one row per place it was found |
| `outbox`, `outbox_delivery` | Written in the sealing transaction |
| `audit_hash_chain` | I-5 formula, per tenant: every blob, manifest, decision and vault read |

**Object storage.** Three buckets, each with its own KMS key. Paths start `{tenant}/{entity}/{source}/{ledger}/{object}/{cut}/`.

| Bucket | Content | Protection |
|---|---|---|
| `ledgerproof-raw` (exists) | Encrypted originals, then typed Parquet per decoder version | Retention lock, plus `If-None-Match: *`, because lock alone still allows a new version under the same key |
| `ledgerproof-published` | Masked Parquet, document index | Retention lock; Layer 02 can only read |
| `ledgerproof-proofs` | Manifests, signatures, daily chain anchors | Retention lock; separate administrators |

## 6. Failure modes

| Failure | Behaviour |
|---|---|
| Process killed at any point | Temporal retries; finished chunks are recognised by key and re-verified, not rewritten |
| Cut expires mid-run (Oracle undo, Snowflake retention), or re-reading a chunk returns different bytes | Run is `ABANDONED`; a new run starts at a new cut. Rows from two cuts are never mixed |
| Row lost, file truncated, total differs | `INCOMPLETE`, not sealed, alert names object, entity and currency |
| Source offers no independent total | `UNPROVABLE`; stays visible downstream after any release |
| Drift that breaks the contract | That object is quarantined and its snapshot cannot seal, even by release, until a new contract version is replayed. Other sources continue |
| Malformed or hostile input | Record or document quarantined; a decoder crash or timeout affects one chunk |
| Tampering in storage or database | `lpi-verify` names the batch; the signed daily anchor exposes a rewritten chain |
| Source slow, in a blackout window or over its cost ceiling | Back off, then open the circuit breaker; readiness shows `STALLED` |
| Expected source never reports | Readiness shows `NEVER_REPORTED` and alerts |
| KMS, vault or identity unavailable | Stop and retry. Never seal unsigned, store unencrypted or change identity |

**Limits of the proof.** It shows that data is unchanged since capture and matches the source's own totals. It cannot show that the source itself was right, and a signature does not independently prove the time.

## 7. Traceability

`AT-n` is acceptance test *n* in section 8 of the brief. Named tests are additional.

| Feature | Modules | Tests |
|---|---|---|
| F1 Connectors | `lpi-connector`, `lpi-conn-*`, `lpi-host` | AT-11, `startup_rejects_writable_grant`, `driver_crash_is_contained` |
| F2 Close triggers | `lpi-orchestrator`, `lpi-types` | AT-2, AT-10, `mixed_signals_join_one_epoch` |
| F3 Extraction | `lpi-capture`, `lpi-host` | AT-1, `lost_cut_never_mixes_rows` |
| F4 Decoding | `lpi-decode`, `lpi-types` | AT-3, AT-4, `null_empty_zero_missing_distinct`, `duckdb_reads_amounts_as_decimal` |
| F5 Landing zone | `lpi-store`, `lpi-capture` | AT-15, `second_put_same_key_refused` |
| F6 Provenance | `lpi-proof`, `lpi-verify` | AT-5, `rust_core_matches_python_reference`, `field_resolves_to_source_bytes` |
| F7 Completeness | `lpi-capture` | AT-6, AT-7, `release_needs_person_and_reason` |
| F8 Contracts, drift | `lpi-contract` | AT-8, `scale_change_held_for_review`, `rename_never_inferred` |
| F9 Security, PII | `lpi-store`, `lpi-api`, `lpi-capture` | AT-12, AT-13, AT-14, `unclassified_field_is_masked`, `vault_read_is_audited` |
| F10 Handoff | `lpi-api`, `lpi-orchestrator`, contract suite | `outbox_survives_crash`, contract suite without Layer 01 code |
| E1 Post-close change | `lpi-capture` | AT-9, `offsetting_changes_detected` |
| E2 Override signals | `lpi-contract` | `missing_override_fields_reported` |
| E3 Quarantine, replay | `lpi-capture`, `lpi-decode` | `replay_twice_creates_no_duplicate` |
| E4 Source protection | `lpi-connector` | `blackout_and_cost_ceiling_respected` |
| E5 Readiness API | `lpi-api` | `absent_source_alerts` |
| E6 Conformance kit | `lpi-conformance` | Runs in CI for every connector |
| E7 Bank simulator | `lpi-sim` | `same_seed_same_bytes`, one test per fault |
| E8 Document safety | `lpi-conn-graph`, `lpi-decode` | `archive_bomb_refused`, `duplicate_keeps_every_location` |

All of it runs under `make gate-L01`. Large-volume and fuzz runs go to CI, not the development laptop.
