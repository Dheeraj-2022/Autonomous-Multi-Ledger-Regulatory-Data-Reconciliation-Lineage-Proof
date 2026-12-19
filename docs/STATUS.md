# Status

| Layer | Name | State | Plan | Evidence |
|---|---|---|---|---|
| L00 | Foundation & golden sandbox | **Built; exit gate implemented, full end-to-end run pending** | [L00-plan](plans/L00-plan.md) | below |
| L01+ | — | not started | — | — |

## L00: what exists

- **Monorepo.** uv + pnpm workspaces per CLAUDE.md section 4.
- **Local stack.** `make up` boots it (Postgres + pgvector, Temporal + UI, MinIO,
  Langfuse v3 + ClickHouse/Redis, OTel). Every image is digest-pinned. See ADR-0004.
- **CI.** Lint, mypy --strict, tests, float-ban, implicit-round and no-skip (semgrep), import
  contracts, gitleaks, dependency audit, terraform validate, and a gate-L00 job.
- **Terraform.** Module skeletons (validate and plan tests only, no apply).
- **`libs/core`.** Money, ISO-4217, RFC 8785 `canonical_bytes`, sha256, UUIDv7, Clock and
  the break taxonomy.
- **Chaos generator (`lp-chaos`).** Three ledgers with 12 labelled break sub-types and a
  parquet ground truth. Evidence PDF and .eml documents carry decoys and prompt injections.
  `run.json` records content hashes ([run.v1](contracts/run.v1.md)).
- **Independent oracle (`lp-oracle`) and manifest verifier (`lp-verify`).** Plus a
  hand-written casebook and the ADR-0002 SQL differential.
- **Golden set v1.** `evals/golden/v1` holds 100 breaks across 12/12 sub-types (≥ 8 each),
  built and checked by `lp-golden`. The labelling rules are in
  [ADR-0005](adr/0005-golden-set-v1-labeling.md).
- **`make gate-L00`.** Runs `tools/gates/l00.py`: 8 steps, stopping at the first failure.
  It streams to `out/gates/L00-gate.log` and writes `out/gates/L00-report.json`.

## L00 exit gate: evidence so far (local, Windows 11, 2026-12-18/19)

| Gate step | Criterion | Result | How it was proven |
|---|---|---|---|
| 0 images | every pinned image present | **PASS**: 11 images | `make gate-L00` |
| 1 stack | healthy < 180 s | **PASS**: 49.3 s cold, 5.8 s warm | `make gate-L00` |
| 2 check | `make check` green | **partial** | Run as separate commands: ruff and format clean; import contracts 7 kept, 0 broken; semgrep 0 findings; mypy --strict clean (163 files). Task suites green: CLI 138, golden + contracts 100, gate 21. **Not yet run under the gate:** the full unit suite + coverage gate, eslint/tsc, actionlint and the integration tests. |
| 3 generate | 100K rows, seed 42, < 60 s | **PASS**: 35.6 s with evidence (1,111 documents) | `lp-chaos generate --seed 42 --rows 100000 --force` |
| 4 verify | recall 100 %, 0 extra | **PASS**: 500/500, missing 0, extra 0, mismatched 0 | `lp-verify --dataset out/chaos/seed-42-rows-100000` |
| 5 determinism | second run, same tree hash | **not run at 100K**. Same-seed byte identity is tested at 2,500 rows (CLI, workers 1 vs 3) and 5,000 rows (library). | `test_chaos_determinism_cli_same_seed` |
| 6 golden validate | 100 records, 12/12, ≥ 6 each | **PASS** | `lp-golden validate evals/golden/v1/golden.jsonl` |
| 7 golden rebuild | byte-equal; dataset_sha256 matches | **PASS**: 3/3 files identical | rebuilt into a scratch dir and compared with `cmp` |

**To close L00:** run `make gate-L00` once to completion (about 10–15 min locally), then
again from a clean clone, as the spec requires (`git clone`, `make bootstrap pull
gate-L00`). Both are owner-scheduled, because these runs are long on this machine.

## Known gaps

1. **Golden v1 has no DENY verdict.** Under amendment A7, no seed-42 break meets a DENY
   condition, so v1 is 100/100 ALLOW. See ADR-0005 for the fix options; any fix needs
   golden v2.
2. **The 1M-row memory test exists but was not run locally.** It is
   `test_chaos_1m_rows_peak_memory_bounded` (`@slow`), skipped at the owner's request to
   avoid long local runs. The spec's "scalable to 10M rows" is therefore not demonstrated
   yet. Run it on CI or a larger host (`make test-slow`).
3. **CI has never run.** Nothing has been pushed yet (plan D7/R12), so every CI job,
   including the gate-L00 job, is unproven on GitHub runners.
4. **The final whole-branch review (plan A11) is still owed.** It reviews Tasks 0–16.

## Next layer

**L01: ingestion and bi-temporal canonical store.** Postgres schemas with `valid_time` /
`system_time`, RLS per tenant, the `audit_hash_chain` table and its triggers (I-3, I-5).
Raw generator files are ingested through Temporal workflows (I-4).
