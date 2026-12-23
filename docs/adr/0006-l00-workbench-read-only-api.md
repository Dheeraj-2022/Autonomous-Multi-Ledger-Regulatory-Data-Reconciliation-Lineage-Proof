# ADR-0006: L00 workbench: a read-only inspection API and a React UI

- **Status:** Accepted (L00, 2026-12-20)
- **Plan:** [L00-workbench-plan](../plans/L00-workbench-plan.md), amendments W1–W8

## Context

The L00 brief lists "UI" and "production service code" as out of scope. The owner then asked for
an operator workbench, so the sandbox can be understood without reading parquet by hand. That
means a FastAPI backend in `services/api` and a React frontend in `apps/workbench`.

L00 has no bi-temporal store, no tenants, no database, no policy engine and no audit hash chain.
Everything the workbench can show is in files: committed repository documents (`docs/STATUS.md`,
`config/`, `evals/golden/v1/`) and git-ignored local artifacts under `out/` (the chaos dataset and
the gate log). Each of those files is immutable once written and content-hashed (run.v1).

CLAUDE.md I-3 says every read API accepts `as_of_valid` and `as_of_system`. No L00 data has a
`system_time`, so honouring those parameters is impossible. Silently ignoring them would make a
client believe it got an as-of read.

## Options

1. **No API.** Keep the static JSON snapshots of the uncommitted draft. Rejected: a second copy of
   the truth that drifts, and the owner asked for an API.
2. **Accept `as_of_*` and ignore them.** Rejected: a silent lie about I-3.
3. **A read-only L00 API that refuses `as_of_*` explicitly.** Chosen.

## Decision

1. `services/api` hosts **an L00 inspection API**, not the production API. Every route is `GET`
   under `/api/v1`. It reads only fixed, allow-listed repository files and the files of a dataset
   listed in its own `run.json` or manifest. It never writes, runs a subprocess, opens a DB, calls
   an LLM or imports `ledgerproof.testing` (contracts `prod-no-testing` and `api-read-only`, plus an
   AST test).
2. **The I-3 exemption.** The L00 inspection routes are exempt from the `as_of_*` rule. A request
   that supplies `as_of_valid` or `as_of_system` gets `400 bitemporal_unavailable`. Every response
   says `meta.temporal_model: "immutable-artifact"`.
3. **Retirement condition.** The exemption ends when Layer 02 lands the bi-temporal canonical
   store (it read "L01" until [ADR-0008](0008-l01-language-split.md) renumbered the layers).
   From then on, any route that serves ledger rows, matches, breaks or lineage must accept and
   honour `as_of_valid` / `as_of_system` (I-3). The inspection routes either do the same or move
   under a path that is clearly marked as file inspection. Removing the exemption needs no new
   ADR; extending it does.
4. **Truth labels.** Every response names its `data_class` (`synthetic-sandbox`,
   `repository-document` or `service-disclosure`) and its source files with their sha256 and
   kind (`repository` or `local-artifact`). Manifest breaks are generator ground truth for testing
   only. Golden verdicts are `provisional-L00` labels, never Cedar decisions. Gate state comes from
   `docs/STATUS.md`, and the local gate log is reported separately.
5. **Integrity, narrowly.** `GET /runs/{id}/integrity` re-hashes files with the run.v1 recipe
   and reports the computed hashes next to the stored ones. It proves file integrity only. It does
   not rerun `lp-verify` and proves nothing about reconciliation correctness.
6. **Local only.** It binds `127.0.0.1` by default and has no auth. It is not hardened for exposure.

## Consequences

- The workbench shows only what L00 has. Missing artifacts are reported as missing, never filled in.
- The API has its own parquet, PDF and e-mail readers (it may not import `ledgerproof.testing`).
  That independence is deliberate and matches `lp-verify`.
- The TypeScript types are generated from the API's OpenAPI document, so the two cannot drift
  without a test failing.
- Layer 02 inherits a clear obligation (decision 3) instead of an exception nobody remembers.
