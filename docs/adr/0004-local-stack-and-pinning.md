# ADR-0004: Local stack, image pinning and health contracts

- **Status:** Accepted (L00, 2026-12-13)
- **Deciders:** project owner (plan approval; MinIO image choice on 2026-12-13), principal engineer
- **Scope:** `infra/compose/` for local development and CI only. Production infrastructure is
  terraform (Task 8) and is not decided here.

## Context

Later layers need Postgres (+pgvector), Temporal, object storage with object lock, Langfuse
(which brings ClickHouse and Redis) and an OpenTelemetry collector. All of them must be
reproducible from a clean clone: `make pull && make up` must give the same bytes on every
machine, and "up" must mean *working*, not *started*. A stack that reports healthy before
Temporal can serve requests turns into flaky integration tests in every later layer.

Three facts at implementation time forced choices the plan only anticipated as risks:

1. `temporalio/auto-setup` stopped publishing at 1.29.7, while the server is at 1.32.3 (plan R4).
2. MinIO's official images are gone: `minio/minio` and `minio/mc` return 404 on Docker Hub,
   and quay.io requires authentication (plan R3).
3. Langfuse v4 exists, but the L00 brief names Langfuse v3.

## Decision

### Images: every reference is pinned by digest

`tools/check_compose.py` (run by `make lint`) fails if any `image:` or Dockerfile `FROM` lacks
`@sha256:`. The tag is kept beside the digest only so a human can read it; the digest is what
Docker resolves. Digests were resolved with `docker buildx imagetools inspect` on 2026-12-13.

| Service | Image | Digest (sha256) | Why this version |
|---|---|---|---|
| postgres | `pgvector/pgvector:0.8.7-pg16` | `484e8380…122e579f` | Postgres 16 per plan. pgvector 1.0.0 shipped 2026-12-08; five days old, so 0.8.7 is kept for L00 and the bump is a later, separate change. |
| temporal | `temporalio/server:1.32.3` | `58396de4…5d8aa3a3` | Latest stable. |
| temporal-schema, temporal-namespace | `temporalio/admin-tools:1.32.3` | `3543f8b3…49ef40d5` | Same release as the server, so `temporal-sql-tool` matches the server's schema versions. |
| temporal-ui | `temporalio/ui:2.60.1` | `f062bec6…e9fc338e` | Latest stable. |
| minio, minio-init | `cgr.dev/chainguard/minio:latest` | `8f5871e8…bcb24ad5` | Owner decision (below). |
| clickhouse | `clickhouse/clickhouse-server:26.8.63.7` | `5239fbba…b4424987` | 26.8 is the current LTS line. |
| redis | `redis:7.4.12-alpine` | `7f7d30b7…cf287fbe` | Langfuse v3's reference compose uses Redis 7; 7.4 is that line's latest patch. |
| langfuse-worker | `langfuse/langfuse-worker:3.227.1` | `02c87eda…9f8d0579` | Latest v3; the brief names v3. |
| langfuse-web | `langfuse/langfuse:3.227.1` | `314f4d79…9aa5e9d6` | Same release as the worker. |
| otel-collector (build) | `otel/opentelemetry-collector-contrib:0.167.0` | `f563e1c9…64f2b8d0` | Latest stable. |
| otel-collector probe stage | `busybox:1.38.0-musl` | `80e38f9a…9decd6f6` | Static `wget` for the healthcheck (plan R5). |

The full digests live in `infra/compose/docker-compose.yml` and `infra/compose/otel/Dockerfile`;
this table abbreviates them (first and last 8 hex digits, generated from those files) for
reading.

### MinIO: Chainguard image (owner decision, 2026-12-13)

Options put to the owner:

1. **Chainguard `cgr.dev/chainguard/minio`, digest-pinned.** Built from MinIO source by a
   reputable publisher; ships `sh` and `mc`, so one image serves the server, the healthcheck
   and the bucket-creation one-shot. **Chosen.**
2. An older community mirror of the last official release. Unknown provenance. Rejected.
3. Build MinIO from source in-repo. Adds a Go toolchain and a build step to every clean clone
   for a local-only dependency. Rejected for L00.

**Risk:** the free Chainguard tier publishes only `latest`, and old digests can be garbage
collected. If `make pull` reports that the pinned digest is not found, re-resolve the digest
(`docker buildx imagetools inspect cgr.dev/chainguard/minio:latest`), rerun the integration
tests, and record the new digest in a commit. Production never uses this image: it uses the
cloud object store (terraform `object-store`, Task 8).

### Temporal: server + admin-tools one-shots instead of auto-setup (plan R4 fallback)

- `temporal-schema` (one-shot) runs `temporal-sql-tool setup-schema -v 0.0` then
  `update-schema` against the versioned Postgres 12 schema directories, for both `temporal`
  and `temporal_visibility`. Both commands are idempotent, so a rerun on existing volumes is
  safe.
- `temporal` starts only after `temporal-schema` exits 0, and is configured by the server's
  embedded template through environment variables (`DB=postgres12`, `POSTGRES_SEEDS`, …).
  `TEMPORAL_ALLOW_NO_AUTH=true` makes the local no-auth mode explicit; the server warns that
  this setting will become required.
- `temporal-namespace` (one-shot) registers the `default` namespace with 72h retention after
  `temporal` is healthy (see "Findings" for why it still retries).

### Health contracts: "healthy" means "serves its first real request"

| Service | Healthcheck | What it proves |
|---|---|---|
| postgres | `pg_isready -h 127.0.0.1 -d ledgerproof` | TCP listener up and the `ledgerproof` DB accepts connections (not just the init-phase unix socket). |
| temporal | `wget` `GET /api/v1/namespaces/temporal-system` on 7243 | The frontend answers a persistence-backed `DescribeNamespace`, not just "process started". |
| temporal-ui | `wget /` on 8080 | UI served. |
| minio | `mc ready local` | Server reports ready for I/O. |
| clickhouse | `clickhouse-client` `SELECT 1` | Query path works. |
| redis | `redis-cli ping` with `REDISCLI_AUTH` | Auth works (the password is not on the command line). |
| langfuse-worker | `wget :3030/api/health` | Worker HTTP up on all interfaces. |
| langfuse-web | `wget :3000/api/public/health` | Public API up (after its migrations). |
| otel-collector | `/probe/busybox wget :13133/` | Collector's health extension reports ready. |

**One-shots** (`temporal-schema`, `temporal-namespace`, `minio-init`) carry the label
`ledgerproof.oneshot: "true"` and `restart: "no"`. Dependents wait with
`service_completed_successfully`. `tools.stack up` treats a one-shot as done only when it has
exited 0; any non-zero exit fails the bring-up at once with that service's logs.

`tools.stack up` starts its 180 s budget **before** `docker compose up --detach`, because that
command itself blocks while `depends_on` conditions settle. Pulling is excluded from the
budget (`make pull` is a documented prerequisite, plan D4).

### Secrets, roles and ports

- `tools/dev_env.py` generates the gitignored `infra/compose/.env` with `secrets.token_hex`
  values; it prints counts, never values. Compose references every secret as
  `${VAR:?run make up}`, so a missing value is a hard error, never an empty password.
  `check_compose` rejects literal secrets (by variable name, and inside URL userinfo), any
  `${VAR:-default}` that is not an `LP_*` host override, and any required variable that
  `dev_env` does not generate. A literal `true`/`false` is accepted for a secret-like *name*
  (`TEMPORAL_ALLOW_NO_AUTH`): a boolean cannot be a credential.
- Postgres has one login role per consumer (`ledgerproof`, `temporal`, `langfuse`), each
  owning only its databases; `ledgerproof` is not a superuser. The integration suite checks
  both.
- Every published port binds to `127.0.0.1`; the integration suite checks the live
  `docker compose ps` output, not just the file. Postgres defaults to host port 55432 and the
  Temporal UI to 8233, avoiding a host Postgres on 5432 and the common 8080. All host ports are
  `LP_*` overridable.

## Findings during bring-up (evidence)

| Symptom | Root cause | Fix | Evidence after fix |
|---|---|---|---|
| `langfuse-worker` unhealthy at 119 s | Docker sets `HOSTNAME` to the container id; the worker binds to `$HOSTNAME`, i.e. one container IP, so `127.0.0.1:3030` refused. | `HOSTNAME: 0.0.0.0` in the shared Langfuse env (commented). | Worker healthy in every run since. |
| Redis log: "Socket timeout … 30000ms", ~120/min, 30 blocked clients | Langfuse 3.227.1 defaults `REDIS_SOCKET_TIMEOUT_MS=30000`, which kills idle BullMQ blocking reads; `0` disables it. | `REDIS_SOCKET_TIMEOUT_MS: "0"` (commented). | 0 timeout errors over the following runs. |
| Worker Prisma errors at start | Worker and web raced to run DB migrations. | Worker `depends_on` web `service_healthy`. | No Prisma errors. |
| Stack "healthy in 19.8 s", wall clock 1 m 28 s | Timer started after `compose up -d`, which blocks on `depends_on`. | Timer starts before `compose up`; unit test where the fake `up` takes 60 s asserts "healthy in 60.0s". | Reported times now match wall clock (table below). |
| Cold run: `temporal-namespace` exited 1, "context deadline exceeded" | Old healthcheck (`cluster-info`) passed ~3 s after start, before namespace operations worked. | Healthcheck is now `DescribeNamespace(temporal-system)`; the one-shot also retries, bounded at 60 × 2 s, with `--command-timeout 5s` per call and the last error printed on give-up. | All three cold cycles: "namespace default is registered (attempt 2)". The first attempt still fails even after the stronger healthcheck, so the bounded retry is load-bearing, not decoration. |

## Cold-start measurements (2026-12-13)

Each cycle: `make nuke` (containers and volumes removed; 0 `ledgerproof` volumes left), then a
timed `make up`, then `make test-integration`. Images pre-pulled. Host: Windows 11, Docker
Desktop 28.3.0 (WSL 2 kernel 6.6.87.2), 7.6 GiB visible to Docker.

| Cycle | `stack healthy in` | Wall clock | Integration |
|---|---|---|---|
| 1 | 91.1 s | 92 s | 8 passed |
| 2 | 82.8 s | 84 s | 8 passed |
| 3 | 102.8 s | 104 s | 8 passed |

Idle memory after cycle 3 (`docker stats --no-stream`): about 2.2 GiB in total. The largest
were langfuse-web 1.15 GiB, langfuse-worker 460 MiB, clickhouse 216 MiB (capped at 2 GiB by
`config.d/ledgerproof.xml`) and postgres 158 MiB. The README asks for ~4 GB free to leave
headroom for ClickHouse merges and Langfuse ingestion.

## Consequences

- Bumping any image is a reviewed one-line change to a digest, followed by `make pull`,
  `make up` and `make test-integration`; `check_compose` blocks unpinned references.
- The Chainguard digest may vanish (above); the failure is loud (`make pull` errors) and the
  fix is mechanical.
- Langfuse uses the MinIO root credentials for its S3 uploads. That is acceptable only because
  the stack is local and loopback-bound; production Langfuse (if any) gets scoped credentials
  from terraform.
- Temporal runs with no auth locally (`TEMPORAL_ALLOW_NO_AUTH=true`); it is reachable only on
  loopback. Production auth is a later-layer decision.
- 80–105 s cold start fits the 180 s budget with margin, but most of it is Temporal schema
  setup and Langfuse migrations; adding services must re-measure.
- pgvector 1.0.0, Langfuse v4 and newer Redis lines are deliberately deferred; each needs its
  own change with this ADR's evidence rerun.
