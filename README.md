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
make gate-L00      # the Layer 0 exit gate (also checks that `make pull` was done)
make down          # stop (keeps volumes); `make nuke` also deletes volumes
```

`make help` lists every target.

## Layout

See CLAUDE.md §4. Python packages are PEP 420 namespace portions under `ledgerproof.*`
(`libs/*/src`, `services/*/src`), with one `uv.lock`. The TypeScript workbench lives in
`apps/workbench` (pnpm, one `pnpm-lock.yaml`). Versioned business rules are in `config/`,
dev and gate tooling in `tools/`, and decisions in `docs/adr/`.
