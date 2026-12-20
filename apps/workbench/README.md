# apps/workbench

Operator workbench for **Layer 00 (foundation and golden sandbox)**. It is read-only. It shows
the L00 gate state, the synthetic datasets with their labelled breaks and evidence, golden set
v1, and the evidence behind the exit gate.

Every value comes from the local **L00 read-only API** (`services/api`, `lp-api`). The workbench
bundles no data, runs nothing and writes nothing, and it never claims the exit gate has passed.

## Run it

Two terminals, from the repository root:

```bash
make api            # lp-api on http://127.0.0.1:8700
make workbench      # Vite dev server on http://127.0.0.1:5173, proxying /api to the API
```

If no dataset exists yet, the screens say so and show the command that creates it:

```bash
uv run lp-chaos generate --seed 42 --rows 100000 --force
```

| Setting | Default | Change with |
|---|---|---|
| API base URL used by the browser | `/api/v1` (same origin, proxied) | `VITE_LP_API_BASE` at build time |
| Proxy target for `/api` (dev and preview) | `http://127.0.0.1:8700` | `LP_API_URL` |
| Dev server host / port | `127.0.0.1` / `5173` (preview: port + 1) | `LP_WORKBENCH_HOST`, `LP_WORKBENCH_PORT` |

Other commands (all go through `python -m tools.ts`, which calls `node` directly because the
repository path contains spaces and `&`):

```bash
uv run --frozen python -m tools.ts test             # vitest (also part of `make test`)
uv run --frozen python -m tools.ts build            # static site in apps/workbench/dist
uv run --frozen python -m tools.ts preview          # serve dist/, proxying /api
uv run --frozen python -m tools.ts gen-api --check  # schema.d.ts matches openapi.json
make lint-host typecheck                            # eslint and tsc, among others
```

## Stack

React 19 + Vite 7 + TypeScript (strict, `exactOptionalPropertyTypes`, `skipLibCheck` off).
Vite's esbuild compiles JSX from tsconfig, so there is no Vite React plugin (and no Fast
Refresh). Routes are hash routes (`src/lib/route.ts`). Charts are CSS bars.

| Dependency | Why |
|---|---|
| `react`, `react-dom` | UI runtime. JSX text is escaped, so hostile document text is never parsed as HTML. |
| `@types/react`, `@types/react-dom` (dev) | Strict typing. |
| `openapi-typescript` (dev) | Generates `src/api/schema.d.ts` from the API's OpenAPI. No runtime footprint. It warns that it wants TS 5; generation works on TS 6. |
| `@testing-library/react`, `jsdom` (dev) | DOM tests for the error, unavailable, provisional and untrusted-text states. |
| `vite`, `vitest`, `@types/node` (dev) | Dev server, build and tests. |

## The API contract

- `src/api/openapi.json` is the committed snapshot: `uv run --frozen lp-api openapi --out
  apps/workbench/src/api/openapi.json`. An API test fails if it drifts from the live app.
- `src/api/schema.d.ts` is generated from it by `scripts/gen-api.mjs`. `src/api/schema.test.ts`
  fails if it is stale. Never edit either file by hand.
- `src/api/types.ts` only aliases the generated types. No model is hand-written.
- `src/api/client.ts` is the only way to data. It checks the `{meta, data}` envelope, turns
  anything else into an `ApiError` (`http`, `network` or `decode`), and never returns fallback
  data. Views get it from `ApiContext`, so tests inject a fake `fetch`.

## Screens

| Screen | What it shows |
|---|---|
| Overview | Layer state from STATUS.md, gate steps in words, the golden-source run's identity and break summary, available and unavailable capabilities. |
| Dataset runs | Runs on this machine; run detail tabs: identity (with a quoted verifier result only if STATUS.md records one), configs, files, untrusted samples, manifest summary, and an on-demand integrity check (computed and stored hashes kept apart). A generate-command composer. |
| Break explorer | Run picker, server-side filters and paging, break detail with refs, findings and exact deltas. Banner: generator ground truth, not a detected break. |
| Evidence inspector | Documents by format, kind, decoy and injection; metadata, facts and a preview as inert text with labelled fact and injection lines. Scanned PDFs: "OCR unavailable — no preview". |
| Golden set | Live validation, coverage by sub-type, records. Every verdict is `provisional-L00`, not a Cedar decision. Citations link to the inspector only when the source dataset is present locally. |
| Gate & audit | STATUS steps grouped by state, exit gate pending, the local gate log in a separate panel with its disagreements, config and dataset hashes. No audit hash chain exists in L00. |

Every screen has loading, unavailable (with the command that creates the artifact), error (code,
message, Retry) and empty-filter states.

## Ground rules the UI follows

- **Money** is the API's exact decimal string plus its currency code, shown verbatim. No
  `Number` or `parseFloat` touches an amount; comparisons use BigInt (`src/lib/decimal.ts`).
- **Labels are test truth.** Breaks are generator labels, never detections. Verification is
  quoted from STATUS.md, never claimed.
- **Evidence is hostile.** Untrusted text renders as React text nodes only. eslint bans
  `dangerouslySetInnerHTML` and HTML-string DOM writes; a test proves `<script>` and
  `<img onerror>` stay literal.
- **Gate state** comes from STATUS.md. The local gate log is shown separately and is not
  authoritative.
- **Not claimed:** ingestion, reconciliation, investigation, Cedar decisions, approvals,
  write-back, the audit hash chain, bi-temporal queries.
