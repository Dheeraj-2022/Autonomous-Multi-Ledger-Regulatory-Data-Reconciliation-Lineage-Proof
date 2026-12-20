# Ledgerproof

Autonomous multi-ledger regulatory data reconciliation and lineage proof.
Gateway ↔ bank ↔ GL reconciliation with deterministic math (DuckDB SQL / `Decimal`), agentic
investigation behind typed tools and Cedar policy, bi-temporal storage, Temporal durability, and
a per-tenant SHA-256 audit hash chain. The engineering law lives in
[`.claude/claude.md`](.claude/claude.md); layer status is in [`docs/STATUS.md`](docs/STATUS.md).

## Prerequisites

| Tool | Version | Notes |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | 0.11.x | Installs CPython 3.12 itself (`uv python install 3.12`). |
| Node.js | ≥ 22 | `.nvmrc` |
| pnpm | 10.26.x | `packageManager` in `package.json` |
| Docker + Compose v2 | Docker ≥ 28 | ~4 GB RAM free for the local stack |
| GNU Make | ≥ 3.81 | Windows: GnuWin32 or ezwinports make. Recipes run under `cmd.exe` and `sh`. |

semgrep, gitleaks, actionlint and terraform run as digest-pinned containers, so there's nothing to install for them.

## Quickstart

```bash
make bootstrap     # uv sync --frozen, pnpm install --frozen-lockfile, local secrets in infra/compose/.env
make pull          # REQUIRED before `make up`: pulls/builds every pinned image (not counted in the 3-min budget)
make up            # boots the stack and waits until every service is healthy (< 180 s)
make check         # lint, typecheck, unit + property + integration tests, coverage gates
make audit         # known-vulnerability audit of the Python and JS lockfiles
make secrets-scan  # gitleaks over the full git history (findings are redacted)
make gate-L00      # the Layer 0 exit gate (also checks that `make pull` was done)
make down          # stop (keeps volumes); `make nuke` also deletes volumes
```

`make help` lists every target.

## Local stack

Everything binds to `127.0.0.1` only. Ports that commonly clash are moved off their
defaults, and any port can be overridden by adding an `LP_*` line to
`infra/compose/.env` (keep the generated secrets).

| Service | URL / address | Override |
|---|---|---|
| Postgres 16 + pgvector (DBs `ledgerproof`, `temporal`, `langfuse`) | `127.0.0.1:55432` | `LP_POSTGRES_PORT` |
| Temporal frontend (gRPC) | `127.0.0.1:7233`, namespace `default` | `LP_TEMPORAL_PORT` |
| Temporal UI | <http://127.0.0.1:8233> | `LP_TEMPORAL_UI_PORT` |
| MinIO (S3 API; buckets `langfuse`, `ledgerproof-raw` with object lock) | <http://127.0.0.1:9000> | `LP_MINIO_PORT` |
| Langfuse v3 | <http://127.0.0.1:3000> | `LP_LANGFUSE_PORT` |
| OTel Collector (OTLP gRPC / HTTP) | `127.0.0.1:4317` / `127.0.0.1:4318` | `LP_OTLP_GRPC_PORT`, `LP_OTLP_HTTP_PORT` |

Credentials live in the gitignored `infra/compose/.env`, which `tools/dev_env.py` generates
(the Langfuse login is `LANGFUSE_INIT_USER_EMAIL` / `LANGFUSE_INIT_USER_PASSWORD`). Image
choices and pinning: [ADR-0004](docs/adr/0004-local-stack-and-pinning.md).

## Workbench (L00, read-only)

A local operator workbench shows what L00 produced: the gate state from `docs/STATUS.md`, the
synthetic datasets with their labelled breaks and evidence, and golden set v1. It needs no
Docker stack.

```bash
uv run lp-chaos generate --seed 42 --rows 100000 --force   # once: the dataset the screens read
make api            # read-only API (lp-api) on http://127.0.0.1:8700
make workbench      # React workbench on http://127.0.0.1:5173 (proxies /api to the API)
```

Both bind to `127.0.0.1`. The API is `GET`-only and has no auth, so do not expose it. Details:
[`services/api/README.md`](services/api/README.md), [`apps/workbench/README.md`](apps/workbench/README.md),
[ADR-0006](docs/adr/0006-l00-workbench-read-only-api.md).

| Service | URL | Override |
|---|---|---|
| L00 read-only API | <http://127.0.0.1:8700/api/v1> | `lp-api serve --host/--port` |
| Workbench (dev) | <http://127.0.0.1:5173> | `LP_WORKBENCH_HOST`, `LP_WORKBENCH_PORT`, `LP_API_URL` |

## Layout

See CLAUDE.md §4. Python packages are PEP 420 namespace portions under `ledgerproof.*`
(`libs/*/src`, `services/*/src`), with one `uv.lock`. The TypeScript workbench lives in
`apps/workbench` (pnpm, one `pnpm-lock.yaml`). Versioned business rules are in `config/`,
dev and gate tooling in `tools/`, and decisions in `docs/adr/`.
