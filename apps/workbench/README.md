# apps/workbench

Operator workbench for **Layer 00 (foundation and golden sandbox)**. It is read-only. It
explains the sandbox, shows the seed-42 dataset, its labelled breaks, the synthetic
evidence and golden set v1, and the evidence behind the L00 exit gate.

L00 has **no API and no production services**. The workbench reads static JSON fixtures
from `public/fixtures/`. It runs nothing and writes nothing, and it never claims the gate
has passed.

## Run it

```bash
pnpm install                          # from the repository root
pnpm --dir apps/workbench dev         # http://localhost:5173
pnpm --dir apps/workbench build       # static site in apps/workbench/dist
pnpm --dir apps/workbench test        # vitest unit tests
```

Lint and typecheck run as before: `make lint-host` and `make typecheck`, through
`python -m tools.ts`.

## Stack

Vite + Preact + TypeScript (strict, same flags as before). There is no router or chart
library: routes are hash routes (`src/lib/route.ts`) and charts are CSS bars.

| Dependency | Why |
|---|---|
| `preact` | A 4 KB component runtime. JSX escapes text, so hostile document text is never parsed as HTML. |
| `vite` (dev) | Dev server and static build. |
| `vitest` (dev) | Unit tests for the pure modules and the fixtures. |
| `@types/node` (dev) | Types for Vite's own config and declaration files (`skipLibCheck` is off). |

## Where the data comes from

`scripts/extract_fixtures.py` writes every fixture. It only reads, and each fixture records
its source paths and their sha256 at extraction time.

| Fixture | Source | Kind |
|---|---|---|
| `golden.json` | `evals/golden/v1/*` | committed repository files |
| `status.json` | `docs/STATUS.md` (gate table, gaps, what remains) | committed |
| `configs.json` | `config/generator`, `config/recon`, `config/policy` | committed |
| `run-seed-42.json` | `out/chaos/seed-42-rows-100000/run.json`, `manifest/summary.json`, ledger and reference samples | local artifact snapshot |
| `breaks.json` | `manifest/breaks.parquet`, all 500 rows; reference lists capped at 8 per break, with full counts | local artifact snapshot |
| `documents.json` | `manifest/documents.parquet`, the 225 documents filed with the 100 golden breaks | local artifact snapshot |
| `evidence/DOC-*.json` | text of 118 sample documents, rebuilt on the evidence.v1 60-line grid | local artifact snapshot |
| `gate-log.json` | `out/gates/L00-gate.log`, if present | local artifact snapshot |

`out/` is git-ignored, so the dataset fixtures are snapshots. To refresh them, regenerate
the dataset, then re-run the extractor from the repository root:

```bash
uv run lp-chaos generate --seed 42 --rows 100000 --force
uv run --frozen python apps/workbench/scripts/extract_fixtures.py
```

The extractor checks every fact in a bundled preview against its contract locator, and the
fixture records the result (`preview_fact_check`). `src/lib/fixtures.test.ts` fails if a
fixture drifts from the taxonomy, the golden-set facts or the exact-decimal rule.

## Ground rules the UI follows

- **Money** is an exact decimal string plus an ISO-4217 code. Sorting and comparison use
  BigInt (`src/lib/decimal.ts`). No `Number` or `parseFloat` touches an amount.
- **The manifest is test truth.** Breaks shown here are generator labels, never detected
  breaks. The oracle's 500/500 agreement is quoted from STATUS.md, not recomputed.
- **Golden verdicts** are labelled `provisional-L00` and are never presented as Cedar
  decisions. The policy service does not exist yet.
- **Evidence is hostile.** Document text renders as plain text only, and injection payloads
  are marked inert.
- **Gate status** comes from STATUS.md. The local gate log is shown separately, as a local
  artifact.
- **Not claimed:** audit hash-chain verification, live runs, ingestion, matching,
  investigation, approvals and write-back. All of these belong to later layers.

## Replacing the fixtures with an API later

Views depend only on `WorkbenchDataSource` (`src/data/source.ts`). An HTTP-backed
implementation with the same methods can replace `FixtureDataSource` in
`src/data/index.ts` without touching any view.
