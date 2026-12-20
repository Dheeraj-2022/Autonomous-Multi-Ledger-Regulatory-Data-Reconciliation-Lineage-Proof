# L00 workbench: read-only FastAPI backend + React operator UI — plan

**Status:** APPROVED 2026-12-20 with amendments W1–W8 below. The amendments are binding and
override any conflicting text further down.
**Branch:** see D7 / W7.
**Scope:** an L00-only, read-only inspection API in `services/api` and a React workbench in
`apps/workbench` that uses it. It adds no production capability.

## Approval amendments (binding)

| # | From | Amendment |
|---|---|---|
| W1 | D1 | Accepted. Keep the Preact draft's views, styles and helper modules where they still fit. Remove the static fixtures and the extractor so normal UI data comes only through the API. Test data stays in tests. |
| W2 | D2 | Accepted. A missing dataset gives an honest empty state with the exact `lp-chaos` command that creates it. |
| W3 | D3 | Accepted, with ADR-0006. Supplying `as_of_valid` or `as_of_system` gives `400 bitemporal_unavailable`. ADR-0006 records the L00-only exemption and its retirement condition. Parameters are never silently discarded. |
| W4 | D4 | Accepted. Drift checks must be reproducible: the generated TS output is committed, a check regenerates it and compares, and API contract tests run against the schema. There is no handwritten second copy of the response models. |
| W5 | D5 | Accepted, narrowly. The integrity check re-hashes files with the run.v1 recipe and reports **computed** results separately from **stored** hashes. It says it checks file integrity only, and that it does not rerun `lp-verify` or prove reconciliation correctness. Verifier results are quoted from `docs/STATUS.md` **with their source and date**. |
| W6 | D6 | Accepted. Each evidence file's bytes are verified against the manifest SHA-256 before parsing. Preview text is escaped and labelled untrusted in the UI. Scanned PDFs explain that OCR is unavailable. |
| W7 | D7 | Accepted on condition. Inspect Git state first, and don't discard or rewrite existing work. The uncommitted Preact draft is first committed as-is on the new branch (its generated `public/fixtures/` excepted, because the committed extractor reproduces them), so the later conversion is a reviewable diff. No push without explicit go-ahead. |
| W8 | D8 | Accepted. Loopback by default. Host, port and proxy target are configurable. |

---

## 0. Restatement (CLAUDE.md §5.2)

1. Serve what L00 actually produced through a small, versioned, **read-only** FastAPI API. That means
   the STATUS.md gate evidence, the local gate log, committed configs, golden set v1, and the
   seed-42 dataset's `run.json`, manifest, ledgers and evidence. Each payload is labelled with
   where it came from and that it is synthetic.
2. Replace the uncommitted Preact/static-fixture workbench with a React app that reads only that
   API, through a client typed from the API's own OpenAPI schema.
3. Claim nothing L00 does not have. Production reconciliation, Cedar decisions, approvals, the audit
   hash chain and write-back are all listed as unavailable, and the full L00 exit gate is shown as
   still pending.

### Invariants and engineering-law items touched

| Item | How this work touches it | Guard |
|---|---|---|
| I-1 deterministic math | Money is shown only. The API emits exact decimal **strings** and an ISO-4217 code, formatted from parquet `decimal128` with `Decimal`. The UI compares and sorts them with BigInt and never sums or converts. No LLM is involved. | semgrep float-ban over `services/api/src`; Hypothesis round-trip test; an OpenAPI test fails if any money field is typed `number`; strict 100 % coverage on `api/money.py`. |
| I-2 no model-to-DB writes | There are no agents. The API holds no credentials and imports no DB or object-store driver. | New import contract `api-read-only` with a canary test. The existing `prod-no-testing` contract already forbids `ledgerproof.api → ledgerproof.testing`. |
| I-3 bi-temporal reads | There is no bi-temporal store in L00. The API reads immutable, content-hashed files. | **D3** (ADR-0006): `as_of_*` parameters are refused explicitly, never ignored silently. |
| I-4 durable state | No multi-step process is added. Every endpoint is one synchronous, idempotent file read. | No Temporal, no background jobs, no write paths (AST test). |
| I-5 auditability | No audit chain exists. The API recomputes **file content hashes** per run.v1 using `canonical_bytes`. | The UI and API state "no per-tenant audit hash chain exists in L00". Strict 100 % coverage on `api/integrity.py`. |
| Tenancy / RLS | There is no tenant data and no DB. The sandbox is tenant-less. | Every response carries `data_class: "synthetic-sandbox"` or `"repository-document"`. |
| Untrusted input | Evidence text, CSV cells and counterparty names are hostile. | The API returns them as plain strings. React renders text nodes only (no `dangerouslySetInnerHTML`, enforced by an eslint rule and a test). Injection lines are labelled from the manifest locator. |

---

## 1. What the repository actually contains (inspected 2026-12-20)

| Source | Kind | Contents used |
|---|---|---|
| `docs/STATUS.md` | committed | Layer state "Built; exit gate implemented, full end-to-end run pending". 8-row gate table: steps 0, 1, 3, 4, 6 and 7 **PASS**, step 2 **partial**, step 5 **not run at 100K**. "To close L00" text and 5 known gaps. |
| `out/gates/L00-gate.log` | local, git-ignored | An **interrupted** run from 2026-12-19 15:00. images, stack, check and generate PASS. verify started but has no result line. No `L00-report.json`. It **disagrees** with STATUS step 2 (log says check PASS, STATUS says partial). STATUS stays authoritative and the log is shown separately as unreviewed local evidence. |
| `out/chaos/seed-42-rows-100000/` | local, git-ignored | `run.json` (run.v1), `manifest/{breaks,documents}.parquet` (manifest.v1, evidence.v1), `manifest/summary.json`, `ledgers/{gateway,bank,erp}`, `reference/*.csv` (6 files), `run/*.config.yaml`, 1,111 evidence files. |
| `evals/golden/v1/` | committed | `golden.jsonl` (100 records, `golden-v1-NNNN`, all `verdict_provenance: provisional-L00`, all ALLOW; see gap 1), `golden.schema.json`, `source_run.json` (dataset_sha256 `c1345ce5…`). |
| `config/{generator,recon,policy}/*.v1.yaml` + `config/schemas/` | committed | id, version and sha256 of each business-rule config. |
| `libs/core` | committed | `taxonomy` (7 categories, 12 sub-types, C-2 precedence), `currency` (ISO-4217 minor units), `canonical_bytes`, `sha256_hex`. The API may import these. |
| `libs/testing` | committed | Generator, oracle, verify, golden builder. The API **may not** import it (`prod-no-testing`), so the API has its own readers, as `lp-verify` does. |
| `services/api` | committed | Empty package with no dependencies. |
| `apps/workbench` | **uncommitted draft (2026-12-19)** | Vite + **Preact** UI with 6 views, reading ~1.2 MB of static JSON snapshots made by `scripts/extract_fixtures.py`. Strict tsconfig and eslint. vitest tests for the pure modules. Never reviewed or committed. |

**Scope note.** The L00 brief (`L00-spec.md`) lists "UI" and "production service code" as out of
scope. This plan is an owner-requested extension. It is recorded in ADR-0006 so the boundary is
explicit: inspection of L00 artifacts only, read-only, local-only, and no production capability.

---

## 2. Decisions that need your approval (recommendation first)

| # | Decision | Recommendation and why |
|---|---|---|
| **D1** | **The uncommitted Preact draft** | **Reuse its pure modules, styles and view layouts. Convert it to React. Delete the static fixtures (`public/fixtures/`, 119 files) and `scripts/extract_fixtures.py`.** The extractor's parsing logic moves into the API's typed readers. One data path (the API) means no snapshot can drift or be mistaken for live data. Alternative: keep fixture mode as an offline fallback. Rejected because it is a second source of truth and could show stale data as if it were current. |
| **D2** | **Demo data** | **None in the shipped UI.** Every value comes from a repository file or a local L00 artifact, and each payload says which. When the dataset is absent (a clean clone), run-derived screens show "Dataset not generated" plus the exact `lp-chaos` command, never placeholder rows. Hand-written fixtures exist **only inside test files**. Alternative: a committed, labelled 2,500-row demo dataset. Possible, but it adds about 5 MB of binary to git and a second "seed" to explain. |
| **D3** | **I-3 `as_of_valid` / `as_of_system`** | **ADR-0006 exempts the L00 sandbox endpoints**, because they serve immutable content-hashed files and no bi-temporal store exists. Any request carrying `as_of_valid` or `as_of_system` gets **400 `bitemporal_unavailable`** (tested), so a client can never think it got an as-of read. Every response's `meta.temporal_model` is `"immutable-artifact"`. The exemption expires when L01 adds the store; L01 endpoints must comply with I-3. |
| **D4** | **Keeping TS types in step with Pydantic** | **Generate them.** A committed snapshot `apps/workbench/src/api/openapi.json` is written by `lp-api openapi`. `schema.d.ts` is generated from it by `openapi-typescript`. A pytest test fails if the app's live OpenAPI ≠ the snapshot. A vitest test fails if the generated types ≠ the regenerated output. Drift in either direction breaks `make test`. |
| **D5** | **Integrity checking** | **On demand, read-only.** `GET …/integrity` re-hashes every file of a run and recomputes `dataset_sha256`, `evidence_sha256` and `output_sha256` with the run.v1 recipe (`canonical_bytes`). It reports matches and mismatches, and compares `dataset_sha256` with golden `source_run.json`. Separately, every manifest read first checks that parquet's sha256 against `run.json` (cheap) and refuses with 409 on mismatch. Oracle verification (`lp-verify`) is **not** re-run by the API. Its state is quoted from STATUS.md step 4. |
| **D6** | **Evidence preview** | Text PDFs: rebuild the evidence.v1 60-line grid with **pypdf** (moving from dev-only to an `api` runtime dependency). E-mails: stdlib `email`, text/plain only, never the HTML part. Scanned PDFs: **no preview**, with the reason "image-only; no text layer; OCR is a later layer". Each file's sha256 is checked against `documents.parquet` before parsing. Raw PDF bytes are never sent to the browser. |
| **D7** | **Branch** | Create `feat/L00-workbench` from the current `layer/L00-foundation` HEAD (`31a0476`), carrying the uncommitted draft over. One Conventional Commit per slice. No `Co-Authored-By` trailer (owner preference). **No push or PR without your go-ahead.** |
| **D8** | **Ports and local wiring** | API on `127.0.0.1:8700` (no clash with the stack's ports in README). Vite dev and preview proxy `/api` there, so there is no CORS and the browser has one origin. Both are overridable: `lp-api --port`, `LP_API_URL` for the proxy target, `VITE_LP_API_BASE` (default `/api/v1`) for the client. |

---

## 3. Backend design (`services/api`)

### 3.1 Files

```
services/api/
  pyproject.toml                    deps (§5), script lp-api
  README.md                         routes, semantics, setup, what is not available
  src/ledgerproof/api/
    __init__.py                     docstring: L00 read-only inspection API
    app.py                          create_app(settings) -> FastAPI; routers; error handlers; headers
    settings.py                     ApiSettings (frozen): repo_root, chaos_root, gates_root; from_args/env
    cli.py                          lp-api serve [--repo-root --host 127.0.0.1 --port 8700] | openapi --out
    errors.py                       ApiError hierarchy -> {error:{code,message,detail}}
    models/                         Pydantic v2 response models only (extra="forbid", frozen)
      common.py                     Meta, SourceRef, Money, DecimalString, Page[T], ErrorBody
      status.py  gate.py  configs.py  runs.py  breaks.py  documents.py  golden.py  capabilities.py
    readers/                        pure, typed, read-only file loaders; no FastAPI imports
      paths.py                      ArtifactRoots, safe_resolve(), id validators
      money.py                      decimal128/Decimal -> exact string (STRICT coverage)
      integrity.py                  file sha256, run.v1 tree hashes via canonical_bytes (STRICT)
      status_md.py                  STATUS.md parser -> StatusReport
      gate_log.py                   L00-gate.log / L00-report.json parser
      configs.py  runs.py  manifest.py  evidence.py  golden.py
    routes/                         thin: validate params -> call reader -> return model
      meta.py  status.py  runs.py  breaks.py  documents.py  golden.py
  tests/                            test_api_*.py (unique names, per repo rule)
```

Route handlers never touch the filesystem directly. Readers never import FastAPI. Readers take
an explicit `ArtifactRoots` and return Pydantic models or raise typed errors.

### 3.2 Endpoints (all `GET`, prefix `/api/v1`)

Every success body is `{meta, data}`. `meta` = `{api_version:"v1", layer:"L00",
data_class:"synthetic-sandbox"|"repository-document", label_semantics?, temporal_model:"immutable-artifact",
sources:[{path, sha256, kind:"repository"|"local-artifact"}]}`.

| Route | Data | Source |
|---|---|---|
| `/health` | `{status:"ok", service, api_version, layer}`. No clock, no dependency checks. | none |
| `/capabilities` | This API's read-only capabilities, plus a static disclosure of what is **not** built (ingestion, recon API, investigator, Cedar PDP, approvals, write-back, audit hash chain, live runs), each with `available:false` and the layer that owns it per CLAUDE.md §4 / STATUS. | code (static, labelled as such) |
| `/status` | Layer state text, the 8 gate steps `{index, name, criterion, result_text, state, proof}` with `state ∈ passed, partial, not-run, unrecognized`, the "to close" text, and known gaps. `l00_exit: "pending"` unless STATUS says otherwise. | `docs/STATUS.md` |
| `/gate/local-log` | `present`, `report_present`, the steps started and finished in the log, a validated `gate-report.v1` if present, `complete: bool`, and the tail. Labelled "local run log, not reviewed evidence". | `out/gates/*` |
| `/configs` | Each committed config: path, `config_id`, version, sha256, text (YAML, parsed with `safe_load` for id and version). | `config/**/*.v1.yaml` |
| `/runs` | Each dir under `out/chaos/` with `state ∈ complete, incomplete (no run.json), malformed`, plus seed, rows, evidence, config refs, `dataset_sha256`, and `is_golden_source` (`dataset_sha256 == source_run.json`). | `out/chaos/*/run.json` |
| `/runs/{run_id}` | `run.json` (validated), `summary.json`, file counts by top dir, effective configs (text + sha), config hash equality versus the committed configs, and the STATUS step-4 quote as `oracle_verification` (the API never claims its own). | run dir |
| `/runs/{run_id}/samples?lines=` | The first N (≤ 50) raw lines of each ledger file family and each reference CSV, with total line counts. Raw text, untrusted. | run dir |
| `/runs/{run_id}/integrity` | Files checked, missing, extra, mismatched (capped list plus counts), and recomputed versus recorded `dataset/evidence/output_sha256`. Takes seconds. | run dir |
| `/runs/{run_id}/breaks?category&subtype&key_kind&in_golden&q&offset&limit` | A page of break summaries plus facet counts (per category and per sub-type over the filtered set). `limit` ≤ 200. | `manifest/breaks.parquet` |
| `/runs/{run_id}/breaks/{break_id}` | The full row: full ref lists, `contributing_findings`, delta (Money or null), `delta_days`, `fx_snapshot_id`, exposure (Money), root cause, `injection_params` (string), `evidence_doc_ids`, `golden_id` (if any). `label_semantics: "generator ground truth (manifest.v1); test/evaluation only; reconcilers never read it"`. | parquet + golden |
| `/runs/{run_id}/documents?break_id&kind&format&is_decoy&has_prompt_injection&offset&limit` | evidence.v1 document metadata. | `documents.parquet` |
| `/runs/{run_id}/documents/{doc_id}` | Metadata, plus `preview: {available, reason?, headers?, pages: string[][]}`, plus `fact_check: [{fact_id, expected, found, match}]` (deterministic string equality at each locator). | parquet + file |
| `/golden` | 100 record summaries, coverage per sub-type (count, min ≥ 6 met), 12/12 flag, JSON-Schema validation result (`jsonschema`, live), `source_run`, labelling and materiality config refs. `verdict_provenance` must be `provisional-L00`, otherwise 500 `artifact_malformed`. | `evals/golden/v1/*` |
| `/golden/{golden_id}` | The full record: citations, expected action, verdict + `verdict_basis` (Money strings), decoy and injection doc ids. `label_semantics: "provisional L00 label from config/policy/golden_labeling.v1.yaml; not a Cedar decision"`. | golden.jsonl |

**Errors** (one body shape `{error:{code, message, detail}}`):
404 `not_found` (unknown id) · 404 `artifact_unavailable` (dataset or file absent) ·
400 `invalid_parameter` · 400 `bitemporal_unavailable` (D3) · 409 `integrity_mismatch` ·
500 `artifact_malformed` (parse or validation failure, with the file named). Missing data is never
replaced with defaults. Other methods get 405. Headers: `Cache-Control: no-store`,
`X-Content-Type-Options: nosniff`.

### 3.3 Path and id safety

- Ids are regex-validated **before** any filesystem use: `run_id ^[a-z0-9][a-z0-9-]{0,63}$`,
  `break_id ^gt-\d{6}$`, `doc_id ^DOC-\d{8}$`, `golden_id ^golden-v1-\d{4}$`. No endpoint takes a path.
- File paths come only from fixed allow-lists (committed files) or from manifest `relpath`
  values. Both go through `safe_resolve(root, rel)`, which rejects absolute paths, `..`, drive
  letters and backslashes, then `resolve(strict=True)`. It then requires
  `is_relative_to(root.resolve())` and rejects any symlink or junction in the chain.
- The process opens files read-only. An AST test forbids `subprocess`, `os.system`, write modes,
  `write_*`, `unlink`, `mkdir`, `rename` and `shutil` writes in `ledgerproof.api`.
- Binds `127.0.0.1` by default. No auth, because it is local-only, synthetic data and read-only. A
  non-loopback `--host` prints a warning. It is not hardened for exposure, as the README states.

### 3.4 Caching

Parsed manifests are cached per run, keyed on `run.json`'s sha256 plus the parquet sha256 checked
against it. A regenerated dataset therefore invalidates the cache, and a tampered parquet gives a
409, not stale data. Nothing is cached across process restarts.

---

## 4. Frontend design (`apps/workbench`)

### 4.1 Stack

React 19 + react-dom on the existing Vite 7 / vitest / strict-TS setup. Vite's esbuild compiles
JSX using tsconfig `jsx: react-jsx`, so no Vite React plugin is added. The cost is no Fast
Refresh, so an edit reloads the page. The hash router (`lib/route.ts`) and CSS-only charts are kept.

### 4.2 Files

```
apps/workbench/
  package.json  vite.config.ts (proxy /api, jsdom per-file)  tsconfig.json (jsxImportSource react)
  eslint.config.js  (+ react/no-danger via a no-restricted-syntax rule on dangerouslySetInnerHTML)
  README.md
  src/
    main.tsx  app.tsx  config.ts (API base from import.meta.env, explicit default "/api/v1")
    api/openapi.json   (snapshot, generated by lp-api)   api/schema.d.ts (generated)
    api/client.ts      ApiClient: get<Path>() typed by schema; ApiError {kind: http|network|decode, code, status, message}
    api/useResource.ts React hook: {state: loading|ok|error, data, error, retry}; aborts on unmount
    lib/  decimal.ts route.ts taxonomy.ts breaks.ts golden.ts csv.ts inline.ts generateCommand.ts (kept)
    ui/   components.tsx icons.tsx (converted); ProvenanceTag, StateBadge, CopyHash, UntrustedText, ErrorPanel
    views/ Overview Runs Breaks Evidence Golden Gate (.tsx, converted and rewired)
  (deleted) public/fixtures/**  scripts/extract_fixtures.py  src/data/**
```

### 4.3 Screens and workflows

| Screen | What the operator can do |
|---|---|
| **Overview** | A plain-language explainer of L00. Run context from `/runs`, highlighting the golden-source run, with row and break summary, seed and config identity, and dataset hash. Gate progress from `/status` with a text label on each state (not color alone). Remaining exit work. Links to evidence screens. |
| **Dataset runs** | List of runs with state, seed, rows, evidence flag, config ids and hashes, dataset hash, and golden-source match. Run detail tabs: metadata, ledgers (raw samples), reference data, manifest summary (per-sub-type counts), evidence counts, and integrity (a button runs the on-demand check, then shows real results). A "Compose generate command" helper produces a **copyable** `lp-chaos` command. The UI states it cannot run it. |
| **Break explorer** | Run selector. Filters by category (7), sub-type (12), key kind, in-golden, and text search on key or ref. Paged table. Detail shows key and kind, category, sub-type, date, batch, gateway, bank and GL refs with an explanation of how they link (txn → batch → bank line → `journal_id:line_no`), exact delta and currency, `delta_days`, FX snapshot, contributing findings (winner first, per C-2), and root cause. A permanent banner reads "Generator ground truth — not a detected break". |
| **Evidence inspector** | Filter documents by kind, format, decoy and injection. Metadata, facts with page and line locators, decoy status, injection vector and payload id. Preview as monospaced lines with line numbers. Fact and injection lines are marked with text labels. A banner reads "Synthetic, untrusted content — rendered as inert text". Scans show "no preview" with the reason. |
| **Golden set** | 12-sub-type coverage bars (count / min), live schema-validation state, and a records table. Detail shows citations (doc, page, line, span, linking to the inspector when the source dataset is present locally), expected action, verdict and `verdict_basis`. Every verdict has a `provisional-L00` badge and the note "not a Cedar decision". |
| **Gate & audit** | STATUS gate steps grouped as proven, partial, not run and pending. The local gate log is in a separate, labelled panel that notes its disagreement with STATUS where present. Config and run hashes have copy buttons. A statement reads "No per-tenant audit hash chain exists in L00; hashes here are file content hashes". |

Every screen handles loading, `artifact_unavailable` (an explanation and the command that would
produce the artifact), other errors (code, message, Retry), and empty filter results. API errors
are never replaced with content. Accessibility: semantic landmarks, a skip link, focus moved to
the heading on navigation, `aria-current`, visible `:focus-visible` rings, labelled form
controls, tables with `<th scope>`, WCAG AA contrast in both themes, and layouts that reflow to one
column under 900 px.

---

## 5. Dependencies (one line each)

| Package | Scope | Justification |
|---|---|---|
| `fastapi` | api runtime (new) | The requested framework. Pydantic v2 models become the OpenAPI contract that drives the TS types. |
| `uvicorn` (no extras) | api runtime (new) | ASGI server for `lp-api serve`. Plain install, no uvloop or httptools. |
| `pyarrow==26.0.1` | api runtime (already locked) | Reads manifest parquet with exact `decimal128`. `testing` cannot be imported. |
| `pypdf` | api runtime (already locked, dev) | Text-PDF preview grid (D6). |
| `jsonschema`, `pyyaml` | api runtime (already locked) | Live golden schema validation, and config id/version parsing with `safe_load`. |
| `httpx` | dev (new) | Required by FastAPI's `TestClient`. |
| `react`, `react-dom` | workbench runtime (new) | Requested. Replaces `preact` (removed). |
| `@types/react`, `@types/react-dom` | workbench dev (new) | Strict typing (`skipLibCheck` is off). |
| `openapi-typescript` | workbench dev (new) | Generates TS types from the API's OpenAPI (D4). No runtime footprint. |
| `@testing-library/react`, `jsdom` | workbench dev (new) | DOM tests proving the error, unavailable, provisional and untrusted-text states render truthfully. |

`make audit` (pip-audit + pnpm audit) must stay clean after these are added.

---

## 6. Tests (written first, per slice)

**Python (`services/api/tests`, `make test`)**
- `test_api_paths.py`: `..`, absolute, drive letter and backslash rejected; a symlink (POSIX) or
  junction (Windows, `_winapi.CreateJunction`, no admin needed) escaping the root rejected; every id
  regex rejects near-misses.
- `test_api_money.py`: exact strings per currency (JPY 0, INR 2, KWD 3); lossless trim only. Hypothesis:
  `Decimal(s) == value` for any `decimal128(38,10)`; a float input raises.
- `test_api_status_md.py`: the **real** STATUS.md gives 8 steps with states
  `[passed, passed, partial, passed, passed, not-run, passed, passed]` and exit `pending`. A changed
  header or a missing table gives `artifact_malformed`. An unknown result cell gives `unrecognized`, never `passed`.
- `test_api_gate_log.py`: the interrupted log gives `complete=false`, verify started with no result, and no report. A
  `gate-report.v1` with an unknown key is rejected.
- `test_api_runs.py`, `test_api_breaks.py`, `test_api_documents.py`, `test_api_integrity.py`: a
  session fixture generates a **small** dataset (seed 4, 2,500 rows, evidence on, the small config
  that `test_chaos_cli` uses; seconds, not minutes) into `tmp_path` through `ledgerproof.testing`
  (tests may import it; `src` may not). Covered: complete, incomplete and malformed run states;
  filters, facets and paging; money fields are strings; every fact in a text-PDF or e-mail preview
  matches its locator; scans report no preview; a flipped byte in a ledger shows in `integrity`;
  a tampered `breaks.parquet` gives 409; and an unknown `doc_id` gives 404.
- `test_api_golden.py`: the real golden v1 gives 100 records, 12/12 sub-types, min ≥ 6 met,
  schema-valid, all `provisional-L00`. A copy with one record changed to another provenance gives 500.
- `test_api_contract.py`: live OpenAPI == committed snapshot. Every route is GET. No property whose
  name ends in `amount`, `delta` or `threshold` is typed `number`. `?as_of_system=…` gives 400
  `bitemporal_unavailable` on every route. Every 2xx body has `meta.data_class` and `meta.sources`.
- `test_api_readonly.py`: the AST scan of §3.3.
- `tools/tests/test_tools_import_contracts.py`: a canary for the new `api-read-only` contract.

**TypeScript (vitest, `python -m tools.ts test`)**
- `api/client.test.ts`: URLs are built from the explicit base. The error envelope maps to `ApiError`.
  Network failure and non-JSON bodies give errors, **never** fallback data.
- `api/schema.test.ts`: `openapi-typescript(openapi.json)` == committed `schema.d.ts`.
- Existing pure-module tests are kept (decimal, route, csv, inline, generateCommand). `fixtures.test.ts`
  and `source.test.ts` are deleted with the fixtures they test.
- `views/*.test.tsx` (jsdom, fake `fetch` inside each test): loading, error with Retry, and
  `artifact_unavailable` explanation. A golden verdict renders the text "provisional-L00". A gate
  step's state is in text. Evidence containing `<script>` and `<img onerror>` renders as literal
  text with no element created. A money cell shows the exact string with no rounding.

**Manual smoke (reported with real output):** `lp-api serve`, then `curl` each route. Run
`vite build`, then `vite preview`, and click through all six screens with the API both up and down.

---

## 7. Tooling, docs and gate wiring

- `.importlinter`: add `api-read-only` (`ledgerproof.api` must not import DB or object-store drivers or
  `temporalio`). The existing `prod-no-testing` already covers `ledgerproof.testing`.
- `tools/coverage_gate.py`: add `services/api/src/ledgerproof/api/readers/money.py` and `readers/integrity.py`
  to `STRICT_FILES` (money and hash paths, 100 %).
- `tools/ts.py`: add `test` (vitest run), `build` (vite build), `dev` and `gen-api` actions. They call `node`
  directly, as before (R11, `&` in path).
- `Makefile`: `test` also runs `python -m tools.ts test`. New targets `api` (`lp-api serve`) and
  `workbench` (`tools.ts dev`), one command per line (portability rule).
- `.github/workflows/ci.yml`: no new job. `make test` and `make typecheck` already run there after `make bootstrap`.
- Docs: ADR-0006 (scope extension, D3 exemption, read-only boundary). `services/api/README.md`.
  `apps/workbench/README.md`. Root README (a "Workbench" section with ports). `docs/STATUS.md` (a
  workbench row under "what exists". The L00 exit gate state is **unchanged**).
- `make gate-L00` steps are not changed.

---

## 8. Slices (one commit each, tests first)

| # | Slice | Commit |
|---|---|---|
| 0 | ADR-0006, branch, deps (`uv add`, `pnpm add`), `api-read-only` contract + canary, `create_app`, `/health`, `/capabilities`, error envelope, D3 refusal | `feat(api): read-only L00 API skeleton with error envelope and as_of refusal` |
| 1 | `paths`, `money`, `status_md`, `gate_log`, `configs` readers + routes | `feat(api): STATUS, gate-log and config readers` |
| 2 | Golden reader + routes (live schema validation, coverage) | `feat(api): golden set v1 endpoints` |
| 3 | Runs list, detail, samples, integrity (`canonical_bytes` tree hashes) | `feat(api): dataset runs and on-demand integrity` |
| 4 | Breaks reader, filters, facets, detail | `feat(api): manifest break endpoints` |
| 5 | Documents + preview + fact check | `feat(api): evidence document endpoints with safe preview` |
| 6 | `lp-api openapi`, snapshot test, `openapi-typescript` types, `ApiClient`, `useResource` | `feat(workbench): typed API client generated from OpenAPI` |
| 7 | Preact → React conversion of the shell and UI kit; delete fixtures, extractor and `src/data` | `refactor(workbench): React shell on the API client` |
| 8 | Overview + Gate & audit views | `feat(workbench): overview and gate views` |
| 9 | Runs, Breaks, Evidence, Golden views | `feat(workbench): runs, breaks, evidence and golden views` |
| 10 | tools/ts, Makefile, READMEs, STATUS | `chore: wire workbench and API into make; docs` |
| 11 | Full verification (§9), fresh-reviewer pass, REPORT | (fixes as `fix(...)` commits) |

---

## 9. Exact gate commands for this work

Run from the repo root. Long runs are streamed to `.superpowers/sdd/L00-workbench/*.log` with a
`Get-Content -Wait -Tail 30 <log>` command handed over before they start.

```bash
uv sync --all-packages --frozen && pnpm install --frozen-lockfile
uv run --frozen ruff check . && uv run --frozen ruff format --check .
uv run --frozen lint-imports --no-cache                       # 10 kept, 0 broken
uv run --frozen mypy                                           # strict, 0 errors
uv run --frozen python -m tools.semgrep                        # float-ban/no-skip/implicit-round: 0 findings (Docker)
uv run --frozen pytest services/api tools/tests/test_tools_import_contracts.py tools/tests/test_tools_coverage_gate.py -v
uv run --frozen python -m tools.ts lint                        # eslint --max-warnings=0
uv run --frozen python -m tools.ts typecheck                   # tsc strict
uv run --frozen python -m tools.ts test                        # vitest
uv run --frozen python -m tools.ts build                       # vite build succeeds
make test                                                      # full unit+property suite + coverage gate (≥90 %, strict 100 %)
make audit                                                     # pip-audit + pnpm audit clean
# smoke
uv run --frozen lp-api serve &  curl -s 127.0.0.1:8700/api/v1/status
```

**Not part of this work:** `make gate-L00` and the clean-clone run (still owner-scheduled), and the
integration tests (they need the Docker stack and are unaffected).

---

## 10. Risks

| # | Risk | Mitigation |
|---|---|---|
| R1 | The STATUS.md table format changes and the parser silently misreads it | Strict parser: exact header match, else `artifact_malformed`. Unknown results become `unrecognized`. The test runs on the real file. |
| R2 | pypdf glyph coordinates are floats, which trips the float-ban | Confined to `readers/evidence.py` with `# nosemgrep: lp-float-ban -- PDF glyph coordinates, not money` (the sanctioned form, plan §2). They are converted to integer line and column at once. |
| R3 | Symlink tests need privileges on Windows; skipping is banned | Use directory junctions via `_winapi.CreateJunction` (no admin) on Windows and `os.symlink` on POSIX. |
| R4 | The integrity check on the 100K dataset is slow | On demand only, with the elapsed time in the response. It hashes only the files listed. Expected a few seconds; measured and reported. |
| R5 | `openapi-typescript` output changes between versions | The version is pinned by the lockfile. The snapshot test shows the diff. |
| R6 | React 19 + `exactOptionalPropertyTypes` + `skipLibCheck:false` friction | Found by the first `tsc` run in slice 7. Fix in our code. Never relax compiler flags without asking. |
| R7 | Labels could be mistaken for detections | Server-side `meta.label_semantics`, plus fixed UI banners on Break and Golden screens, plus tests that assert the banner text. |
| R8 | The local gate log contradicts STATUS (step 2) | Shown side by side. STATUS is authoritative. The UI names the disagreement and does not resolve it. |
| R9 | `make test` grows (API dataset fixture + vitest) | The small dataset is session-scoped and generated once. Time is measured and reported. |

## 11. Out of scope

Running the generator, oracle, verifier or gate from the UI or API. Any write endpoint.
Auth and multi-tenancy. A DB. Temporal. Cedar. LLMs. OCR of scanned PDFs. Serving raw PDF bytes.
Deployment beyond local `127.0.0.1`. Push or PR without approval.
