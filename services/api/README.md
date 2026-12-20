# services/api (`lp-api`)

The **L00 read-only inspection API**. It serves what Layer 00 actually produced: the gate state
in `docs/STATUS.md`, the local gate log, the versioned configs, golden set v1, and the synthetic
datasets that `lp-chaos` writes under `out/chaos/`. The workbench (`apps/workbench`) reads it.

It runs nothing and writes nothing. There is no database, no Temporal, no policy engine, no
LLM, and no reconciliation. Scope, boundary and the bi-temporal exemption are decided in
[ADR-0006](../../docs/adr/0006-l00-workbench-read-only-api.md).

## Run it

```bash
make api                                            # = uv run --frozen lp-api serve
uv run --frozen lp-api serve --host 127.0.0.1 --port 8700 --repo-root .
uv run --frozen lp-api openapi --out apps/workbench/src/api/openapi.json
```

- It binds `127.0.0.1:8700` by default. A non-loopback `--host` prints a warning. It has no
  auth and is not hardened for exposure: keep it on loopback.
- `--repo-root` defaults to `LP_REPO_ROOT`, then the current directory. A directory that is not
  a Ledgerproof checkout exits with code 2.
- Swagger UI and ReDoc are off because they load a CDN. The schema is at `/api/v1/openapi.json`.
- Most screens need a dataset. Create the one L00 uses with
  `uv run lp-chaos generate --seed 42 --rows 100000 --force`.

## Semantics

- **Every route is `GET`.** There is no write endpoint.
- **Success:** `{ "meta": Meta, "data": ... }`. `meta` says where the data came from:
  `data_class` (`synthetic-sandbox`, `repository-document` or `service-disclosure`),
  `label_semantics` (for example, "generator ground truth, not detected breaks"),
  `temporal_model: "immutable-artifact"`, and `sources[]` (each file read, with its sha256).
- **Error:** `{ "error": { "code", "message", "detail" } }`.

  | Status | Codes |
  |---|---|
  | 400 | `invalid_parameter`, `bitemporal_unavailable` |
  | 404 | `not_found`, `artifact_unavailable` (`detail` holds the command that creates the artifact) |
  | 405 | `method_not_allowed` |
  | 409 | `integrity_mismatch` (a file's bytes differ from the hash its record states) |
  | 500 | `artifact_malformed` |

- **No silent defaults.** A missing or broken artifact is an error, never an empty result.
- **Bi-temporal parameters are refused.** I-3 requires every read to accept `as_of_valid` and
  `as_of_system`. L00 has no bi-temporal store, so supplying either returns `400
  bitemporal_unavailable` rather than being ignored. This L00-only exemption (ADR-0006) retires
  when L01 lands the bi-temporal store.
- **Money** is an exact decimal string plus an ISO-4217 code, padded to the currency's minor
  units. Never a JSON number.
- **Untrusted text.** Samples, evidence previews and log tails are marked `untrusted`. Evidence
  bytes are checked against the manifest sha256 before parsing. Text PDFs are previewed with
  pypdf; e-mails show the `text/plain` part only; scanned PDFs get no preview (no OCR in L00).
- Every response carries `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.

## Endpoints (`/api/v1`)

| Route | Serves |
|---|---|
| `GET /health` | Liveness and service identity. |
| `GET /capabilities` | What is available, and what is not, with the owning layer. |
| `GET /status` | `docs/STATUS.md` parsed strictly: gate steps (passed, partial, not-run, unrecognized), exit gate `pending`, known gaps. |
| `GET /gate/local-log` | `out/gates/L00-gate.log` and any report, with `status_disagreements`. STATUS.md is authoritative. |
| `GET /configs` | The versioned config files with id, version and sha256. |
| `GET /golden` | Golden v1 summary: live schema validation, coverage by sub-type, verdict counts, source run. |
| `GET /golden/{golden_id}` | One record. `verdict_provenance` is always `provisional-L00`. |
| `GET /runs` | Runs under `out/chaos/` (complete, incomplete or malformed) and the create command. |
| `GET /runs/{run_id}` | Run identity, configs, manifest summary and file counts. A verifier result only as a quote from STATUS.md. |
| `GET /runs/{run_id}/samples?lines=1..50` | First lines of each ledger and reference file (untrusted). |
| `GET /runs/{run_id}/integrity` | On-demand re-hash with the run.v1 recipe: computed vs stored hashes. File integrity only: it does not rerun `lp-verify`. |
| `GET /runs/{run_id}/breaks` | Manifest breaks, paged, filtered by `category`, `subtype`, `key_kind`, `in_golden` and `q`. Facets count the whole run. |
| `GET /runs/{run_id}/breaks/{break_id}` | One break: findings, refs, injection parameters, golden id. |
| `GET /runs/{run_id}/documents` | Evidence documents, paged, filtered by `break_id`, `kind`, `format`, `is_decoy` and `has_prompt_injection`. |
| `GET /runs/{run_id}/documents/{doc_id}` | One document with its safe preview and per-fact locator check. |

## Not available in L00

Ingestion and the bi-temporal store (L01), reconciliation (L03), investigation, Cedar policy
decisions, approvals, write-back, the audit hash chain (L01) and starting generator runs.
`GET /capabilities` lists these with their owning layer.

## Guards

- Import-linter contract `api-read-only`: no DB drivers, duckdb, sqlite3, redis, object-store
  clients, temporalio, subprocess or shutil.
- `tests/test_api_readonly.py`: an AST scan that forbids writes, renames and deletes.
- Ids are regex-checked before any filesystem use. Paths go through `safe_resolve`, which
  refuses traversal, absolute paths, drive letters, backslashes, symlinks and junctions.
- `readers/money.py` and `readers/integrity.py` are held to 100 % coverage.

## Tests

```bash
uv run --frozen pytest services/api
```

A session fixture runs the real `lp-chaos` CLI once (seed 1, 2,500 rows, evidence on), so the
suite exercises real artifacts rather than mocks.
