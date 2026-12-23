# Layer 01: conflicts, open questions, defaults and sources

Companion to [design.md](design.md). Checked on 2026-12-23.

## 0. Owner decision, 2026-12-23

The owner approved the design with its defaults and added a condition: use Rust only if it helps the application and runs faster than Python. Where the sections below differ, this section wins.

| Item | Outcome |
|---|---|
| C1, C2, C3 | **Changed by the condition.** Layer 01 is Python. Rust is limited to the record core and must first win a benchmark. Totals run in DuckDB or Python integers, so I-1 needs no amendment. Workflows use Temporal's Python SDK, already the constitution's choice |
| C4 to C8 | Approved as recommended |
| Q1 | Approved, narrowed to the record core |
| Q2 | Default A: a run started by a person reads the source as that person, or is refused |
| Q3 | Yes: a source aggregate counts, and its weaker grade is shown |
| Q4 | A named person releases each daily document batch |
| Q5 | Yes: ingest the L00 sandbox files, including MT940 |
| Q6 | Rust container: **approved** on 2026-12-23, for the benchmark only (plan, P4). Oracle image: **not used**; on 2026-12-23 the owner chose PostgreSQL for the Phase 1 connector (plan, P3). An Oracle connector needs its own decision later |

**Why Rust is limited to the record core**

| Work | Limited by | Python today | Choice |
|---|---|---|---|
| Decode, commit and hash each record | CPU | 71 microseconds per 200-byte record, about 14,000 per second per core (Python 3.12.13, i5-11320H) | Rust, if it wins the benchmark |
| Reading Oracle, Db2, Snowflake, Microsoft 365 | Network and source | Current drivers published by the vendors. The Rust `oracle` crate was last released in January 2025 | Python |
| Workflows, API, storage, sealing | Network and database | Mature SDKs, already in the repository's stack | Python |
| Existing L00 services and tools | Not affected by Layer 01 | They meet their budgets, and L00's golden data depends on their exact output | Leave as they are |

The Rust speed is **not measured yet**, because no Rust toolchain is available. The benchmark decides, not an assumption.

## 1. Conflicts between the brief and this repository

The brief says to report conflicts before choosing. Each row has a recommendation; approving Q1 approves all of them.

| # | The repository says | The brief says | Recommendation |
|---|---|---|---|
| C1 | Python and TypeScript (`CLAUDE.md` sections 0 and 2, `services/ingestion` is a Python package) | Rust | Rust for Layer 01 only, inside `services/ingestion/`. Equivalent rules: clippy with warnings as errors, a ban on `f32`/`f64` in our crates, `forbid(unsafe_code)`, the same coverage limits. The Python package stays as the Layer 02 contract suite |
| C2 | I-1: aggregation and totals run in DuckDB SQL or Python `Decimal` | Totals are proved inside Layer 01 | Extend I-1 to allow exact integer arithmetic in Rust |
| C3 | I-4: every multi-step process is a Temporal workflow | An explicit persisted state machine; Temporal is not mentioned | Both. Temporal drives; Postgres holds the state. The Temporal Rust SDK has been generally available since September 2026 |
| C4 | `STATUS.md` and ADR-0006: L01 is ingestion **and** the bi-temporal canonical store. Layer numbers also differ (policy is Layer 8 in `services/policy`, 05 in the brief) | The canonical model is Layer 02 | Follow the brief. Move the canonical store, and the end of ADR-0006's exemption, to Layer 02. Adopt the brief's layer numbers |
| C5 | `services/lineage` owns `audit_hash_chain`; I-5 chains every raw blob | Manifests are chained per source | Both. Layer 01 writes blobs first, so it creates the table. Individual records are covered by the batch's Merkle root, not by one chain row each |
| C6 | Money is `NUMERIC(38,10)` | No value may be rounded; at least 38 digits | Layer 01 keeps unscaled value plus scale. `NUMERIC(38,10)` still applies to the canonical store, so Layer 02 must decide what to do with values that do not fit it |
| C7 | ADR-0003: `1.10` and `1.1` hash the same | Scale must be preserved | No change to `lp-c14n/1`. ADR-0003 already says to carry scale as its own field when it matters, and we do |
| C8 | Plans live in `docs/plans/LNN-plan.md` | `docs/layer-01/design.md` | Both. After approval, the build plan goes to `docs/plans/L01-plan.md`, with ADRs for Rust and the amendments, the proof format, and storage |

**Orchestration options considered for C3**

| Option | For | Against |
|---|---|---|
| **A. Temporal Rust SDK plus a Postgres state table (recommended)** | Keeps I-4, one language, replay tests available | The SDK has been stable for only three months. Its determinism check misses `SystemTime::now()` and `rand`, so we add a lint |
| B. Postgres state machine only | Fewer moving parts | Breaks I-4; we would write our own timers, retries and leases |
| C. Python Temporal workflows calling Rust | Most mature SDK | Two languages on the critical path and a second failure boundary |

## 2. Open questions

Only questions whose answers change the design.

**Q1. Do you approve the changes in section 1, including amending `CLAUDE.md` for Rust?**
The constitution overrides default behaviour, so I will not work around it silently. Without this, Layer 01 must be Python.

**Q2. When a person starts a run, whose permissions read the source?**
The brief says the user's own. That has two effects. Sources that cannot accept a user token cannot be started by hand. A user with partial access captures partial data, which then fails its totals.
- *A (default, as written):* extract as the user; refuse where the source cannot.
- *B (recommended):* the user must first pass an access check with their own token. If it fails, the run is refused. If it passes, the run executes as the workload identity, and both identities are recorded separately. This still meets acceptance test 12, but it relaxes the brief, so it is your decision.

**Q3. Does the source's own `SUM` and `COUNT` at the same cut count as an independent total?**
It is computed by the source engine, not from our rows, so it catches anything lost in transit. It does not catch a wrong filter, because both queries could share the mistake.
- *Default:* yes, and the grade `SOURCE_AGGREGATE` stays visible in the manifest.
- *Stricter:* only ledger balances or file trailers count. More sources then become `UNPROVABLE`.

**Q4. How should documents be released?**
I found no independent total for SharePoint or mail, so every document batch would be `UNPROVABLE` and need a named person each time.
- *Default:* keep documents in separate snapshots, grouped per site or mailbox per day, so they never block a ledger. A person releases each one.
- *Alternative:* a named owner signs a standing release per site, with an expiry date.

**Q5. Should Layer 01 also ingest the L00 sandbox files?**
L00's 100 golden breaks are payment data (gateway, bank and ERP files). None of the brief's sources is a payment gateway, so without this the golden set cannot reach Layer 03 through real ingestion.
- *Default:* yes, through the file connector, using the existing `ledger-files.v1` contract. It adds one small MT940 decoder.

**Q6. May I use these on this machine?**
- Rust 1.100.1 in a digest-pinned container, matching how the repo runs semgrep and terraform. Nothing is installed on Windows. Docker Desktop must be running; it is stopped now.
- The Oracle Database Free image, for the Phase 1 connector. **You** would need to accept Oracle's licence terms. If you would rather not, Phase 1 uses PostgreSQL, which proves the pipeline but not an Oracle cut or Oracle numbers.
- Later, the Db2 Community image, which IBM limits to non-production use. It is Db2 for Linux, so it would not prove Db2 for z/OS.

## 3. What each source can support

This is the main finding of the research: **not every source can reach `COMPLETE`.** Every connector is `NOT TESTED` today.

| Source | Consistent cut | Close signal | Independent totals | User token | Best expected result |
|---|---|---|---|---|---|
| Oracle GL, on-premises | Flashback query at one SCN. Undo can expire unless the bank sets `RETENTION GUARANTEE` | Poll period status | Ledger balances and aggregates at the same SCN | Entra tokens from 19.16, not 21c. On-behalf-of tokens `UNVERIFIED` | `COMPLETE` |
| Oracle GL, Fusion cloud | None found, so `QUIESCED` | A period-status list exists in REST | `ledgerBalances` REST resource | `UNVERIFIED` | `COMPLETE`, weaker cut |
| Db2 for z/OS | Unload with `SHRLEVEL REFERENCE` or from an image copy. The default, `SHRLEVEL CHANGE`, lets rows change during the unload | File arrival | Unload job counts, trailer or balance file from the bank | None found | `COMPLETE` if the bank sends totals |
| Snowflake | `AT(TIMESTAMP)`. Retention is 1 day by default, up to 90 on Enterprise | Poll, file or manual | Balances if the bank keeps them there, else aggregates | Yes, delegated External OAuth | `COMPLETE` |
| SAP GL | None found in OData, so `QUIESCED` | **No released period-status API** (SAP KBA 3656948), so file arrival or manual | The line-item service also returns balances. Suitability `UNVERIFIED` | `UNVERIFIED` | `UNPROVABLE` until the bank supplies a trial balance or the balances prove usable |
| SharePoint | Change token only. An expired token forces a full re-read | Not applicable | None found | Yes | `UNPROVABLE` |
| Mail | Change token per folder | Not applicable | None found | Yes | `UNPROVABLE` |

Two more SAP facts affect planning. SAP documents `API_JOURNALENTRYITEMBASIC_SRV` as being for SAP Analytics Cloud only, so the default is `API_GLACCOUNTLINEITEM_SRV`. SAP Note 3255746 bars third parties from the ODP replication API over RFC, so the design does not use it.

## 4. Defaults chosen

| Topic | Default |
|---|---|
| Phase 1 connector | Oracle, because it tests the hardest claims first: a real cut and 38-digit numbers. Labelled `TESTED: EMULATOR`, since the engine is real but the GL schema is synthetic |
| Oracle driver | `oracledb` 26.2.0, always fetching `NUMBER` as text. No Oracle client install is needed in its thin mode. Money in `BINARY_DOUBLE` columns is quarantined |
| Oracle grants | `READ` and `FLASHBACK`, not `SELECT`, which also permits row locking |
| Mail | Microsoft Graph, limited to named mailboxes with RBAC for Applications. Exchange Web Services is being shut down |
| Events | Outbox plus a pull feed on the API. No message broker until the bank names one |
| Signing | ECDSA P-256 through a KMS trait. Local development uses a software key, and its manifests are marked `dev-key` |
| Audit chain | Only identifiers and hashes go into Temporal history, events and logs, never values |
| Retention locally | Governance mode with short periods |
| Re-check of closed periods | Compare totals often and re-capture fully on a schedule, because equal totals can hide offsetting changes |
| Second run of a period | Same epoch gives a new snapshot version. A re-close gives a new epoch |
| Performance targets | Proposed after Phase 1 measurements, as the brief asks |

## 5. Raise with the bank early

1. **Retention periods and legal holds.** In S3 compliance mode nobody, including the root user, can shorten retention or delete early. No production bucket will be locked until this is settled.
2. **Erasure requests.** Destroying a key can erase a whole batch, not one customer. Per-customer erasure needs a customer key on every record and changes the vault design.
3. **Independent totals.** Especially a trial balance from SAP and totals with every mainframe file.
4. **Source editions.** S/4HANA public cloud, private or ECC; Oracle E-Business Suite or Fusion; Exchange Online or on-premises.
5. **Licences.** SAP RFC SDK (optional), Db2 Connect or ODBC driver, any log-based change capture.
6. **Network.** Snowflake, Microsoft 365 and Fusion are outside the VPC and may need approved egress exceptions.
7. **Cryptography, KMS, cloud provider and data residency.**
8. **Identity provider.** The design assumes Microsoft Entra ID for on-behalf-of tokens.

## 6. Verification log

**Verified by test or source code on this machine**

- DuckDB 2.0.1 reads Parquet `DECIMAL(39,2)` and `DECIMAL(76,2)` as `DOUBLE`, and `DECIMAL(38,s)` exactly. Written with pyarrow 26.0.1.
- `oracle` 0.6.3, `src/sql_value.rs`: whole-number columns under 18 digits are fetched as 64-bit integers, other `NUMBER` columns as text.
- `oracledb` 26.2.0 (Oracle's Python driver), `impl/base/converters.pyx`: holds `NUMBER` as digit text and returns it unchanged when a string is requested. Its default returns a float for non-integers, so the connector must always request text.
- DuckDB 2.0.1 raises an error when a sum passes 38 digits; it does not wrap or round.
- `parquet` 60.2.0 writes and reads `Decimal256`; `temporalio-sdk` 1.4.0 needs Rust 1.92 or later; current stable Rust is 1.100.1.
- No Rust toolchain is on the Windows path, and Docker Desktop is stopped.

**Verified in documentation**

- Temporal Rust SDK: [general availability](https://temporal.io/blog/build-durable-applications-rust-temporal-rust-sdk-now-generally-available), [replay tests and determinism check](https://github.com/temporalio/sdk-rust/tree/main/crates/sdk)
- Oracle: [Flashback privileges and SCN](https://docs.oracle.com/en/database/oracle/oracle-database/23/adfns/flashback.html), [undo retention](https://docs.oracle.com/en/database/oracle/oracle-database/21/adfns/flashback.html), [`NUMBER` precision 38](https://docs.oracle.com/en/database/oracle/oracle-database/23/sqlrf/Data-Types.html)
- Db2 for z/OS: [`UNLOAD` options](https://www.ibm.com/docs/en/db2-for-zos/13?topic=unload-syntax-options-control-statement), [image copy source](https://www.ibm.com/docs/en/db2-for-zos/13?topic=utilities-unload), [Db2 Community licence](https://www.ibm.com/docs/en/db2/12.1?topic=deployments-db2-community-edition-docker)
- Snowflake: [`AT`/`BEFORE`](https://docs.snowflake.com/en/sql-reference/constructs/at-before), [retention](https://docs.snowflake.com/en/user-guide/data-time-travel), [numbers returned as strings](https://docs.snowflake.com/en/developer-guide/sql-api/handling-responses), [Entra delegated access](https://docs.snowflake.com/en/user-guide/oauth-azure)
- SAP: [GL read services](https://userapps.support.sap.com/sap/support/knowledge/en/2821106), [no period-status API](https://userapps.support.sap.com/sap/support/knowledge/en/3656948)
- Microsoft: [drive delta and HTTP 410](https://learn.microsoft.com/en-us/graph/api/driveitem-delta?view=graph-rest-1.0), [message delta](https://learn.microsoft.com/en-us/graph/api/message-delta?view=graph-rest-1.0), [on-behalf-of is for users only](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-on-behalf-of-flow), [EWS shutdown](https://learn.microsoft.com/en-us/exchange/clients-and-mobile-in-exchange-online/deprecation-of-ews-exchange-online)
- S3 and KMS: [Object Lock](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html), [conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html), [signing key types](https://docs.aws.amazon.com/kms/latest/developerguide/symm-asymm-choose-key-spec.html)
- [RFC 9162](https://www.rfc-editor.org/rfc/rfc9162.html) sections 2.1.1 and 2.1.3.2: tree shape and inclusion proof

**Seen only in search results, not read in full**

- Db2 `DECIMAL` (31 digits) and `DECFLOAT` (34 digits) limits
- Oracle's Entra ID version support
- Fusion `ledgerBalances` and period-status resources
- RBAC for Applications in Exchange Online
- SAP Note 3255746. The note text needs a support login, and vendors disagree on its dates

**`UNVERIFIED`: must be settled before the connector that needs it**

- Oracle GL table names for periods, journals and balances
- Whether SAP's released services cover on-premises S/4HANA, and whether their balances can serve as control totals
- Whether SharePoint change queries work with the narrow `Sites.Selected` permission. If not, the app needs read access to all sites
- Whether Oracle, SAP and Fusion accept on-behalf-of tokens. No page I read confirms it
- Whether an SQL API query on Snowflake at a timestamp works for every object type the bank uses. Hybrid tables have limits
- Whether the local MinIO build enforces Object Lock and `If-None-Match` the way S3 does. Tested first in Phase 1
- The memory Oracle Database Free needs next to the existing stack. Docker has 7.6 GiB here
