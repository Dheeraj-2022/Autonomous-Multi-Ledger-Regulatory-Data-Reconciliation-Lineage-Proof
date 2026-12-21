# Status

| Layer | Name | State | Plan | Evidence |
|---|---|---|---|---|
| L00 | Foundation & golden sandbox | **Built; `make gate-L00` PASS end to end from the working copy (2026-12-21); clean-clone run pending** | [L00-plan](plans/L00-plan.md) | below |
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
- **Workbench and read-only API** ([plan](plans/L00-workbench-plan.md),
  [ADR-0006](adr/0006-l00-workbench-read-only-api.md)). `lp-api` (`make api`, 127.0.0.1:8700)
  serves this file, the local gate log, configs, golden v1 and the `out/chaos` datasets with 15
  `GET` routes. It refuses `as_of_*` with `400 bitemporal_unavailable` (L00-only exemption from
  I-3). The React workbench (`make workbench`) reads only that API. Its tests (pytest for the API;
  vitest, eslint and tsc for the UI) run inside `make check` and therefore inside the gate. The
  workbench adds no gate step and does not change the exit gate criteria.

## L00 exit gate: full run (local working copy, Windows 11, 2026-12-21)

One uninterrupted `make gate-L00` at HEAD `cc65ceb` (branch `feat/L00-workbench`, working tree
clean apart from untracked editor settings and the draft scale plan). Result **PASS**, 8/8
steps, exit 0, total ≈ 16.7 min. Report: `out/gates/L00-report.json` (`gate-report.v1`); log:
`out/gates/L00-gate.log`. Both are git-ignored, local evidence.

| Gate step | Criterion | Result | How it was proven |
|---|---|---|---|
| 0 images | every pinned image present | **PASS** | `make gate-L00`: 11 images, 1.3 s |
| 1 stack | healthy < 180 s | **PASS** | `make gate-L00`: healthy in 8.2 s (warm; 49.3 s cold on 2026-12-18) |
| 2 check | `make check` green | **PASS** (843.9 s) | `make gate-L00`: ruff clean; format 249 files; import contracts 10 kept, 0 broken; compose policy OK (12 services); eslint clean; semgrep rule fixtures 3/3 and scan clean; actionlint clean; mypy --strict 208 files, no issues; tsc clean; pytest **2,893 passed**, 10 deselected (slow/integration), 11 min 37 s; coverage gate OK (total 99 %, strict money/hash/oracle paths 100 %); vitest 16 files / 75 tests; integration 8 passed |
| 3 generate | 100K rows, seed 42, < 60 s | **PASS**, thin margin | `lp-chaos generate --seed 42 --rows 100000 --force`: 59.5 s with evidence (35.6–47.6 s on earlier runs; see gap 6) |
| 4 verify | recall 100 %, 0 missing/extra/mismatched | **PASS** | `lp-verify --dataset out/chaos/seed-42-rows-100000`: recall 100.0 %, missing 0, extra 0, mismatched 0; 27.5 s |
| 5 determinism | second run, same tree hash | **PASS** | second generate into `out/chaos/seed-42-rows-100000-again`: both `tree_sha256` = `fc92356f…74acd72` |
| 6 golden validate | 100 records, 12/12 | **PASS** | `lp-golden validate evals/golden/v1/golden.jsonl`: 100 records, 12/12 sub-types |
| 7 golden rebuild | byte-equal; dataset_sha256 matches | **PASS** | `lp-golden build` into `out/gates/golden-rebuild`: 0 differing files; `dataset_sha256` `c1345ce5…db60a` = `source_run.json` |

**To close L00:** run `make gate-L00` once more **from a clean clone**, as the spec requires
(`git clone`, then `make bootstrap pull gate-L00`). That is the only remaining exit item.

## Known gaps

1. **Golden v1 has no DENY verdict.** Under amendment A7, no seed-42 break meets a DENY
   condition, so v1 is 100/100 ALLOW. See ADR-0005 for the fix options; any fix needs
   golden v2.
2. **The 1M-row memory test exists but was not run locally.** It is
   `test_chaos_1m_rows_peak_memory_bounded` (`@slow`), skipped at the owner's request to
   avoid long local runs. The spec's "scalable to 10M rows" is therefore not demonstrated
   yet. The proof harness is now built ([L00-scale-plan](plans/L00-scale-plan.md), approved
   2026-12-21): `make scale-L00` and `.github/workflows/scale.yml`. It runs 1M generate + verify
   + determinism on every PR, and 10M generate against a 1M baseline weekly, with peak RSS
   measured by the stdlib. **No CI run has happened yet** (needs a push). Local evidence so far:
   20K rows PASS; generate peak RSS stays flat (68,788,224 B at 20K). **`lp-verify` does not
   scale to 10M on standard hardware as built.** Its oracle holds the whole dataset in memory:
   127,213,568 B at 20K and 384,012,288 B at 100K, about 3.2 KB per row, so roughly 32 GB at
   10M. **Decided (ADR-0007, 2026-12-21):** L00 claims the generator to 10M rows, and oracle
   verification only up to the largest size a CI scale report shows passing. A streaming oracle
   is follow-up work, not L00.
3. **CI has never run.** Nothing has been pushed yet (plan D7/R12), so every CI job,
   including the gate-L00 job, is unproven on GitHub runners.
4. **Done: the final whole-branch review (plan A11), 2026-12-19.** Four confirmed findings
   were fixed test-first:
   - a Decimal canonical-form hash collision (`1E-1000000` hashed like `0`; see the
     ADR-0003 amendment);
   - the one-way oracle independence contract (now 9 contracts);
   - break and decoy counts computed in Python's default 28-digit context;
   - CI not using the 1,000-example Hypothesis profile.

   Details are in the plan's Task 16 as-built note. Default-config generator outputs and
   golden v1 are unchanged by these fixes.
5. **`make gate-L00` has not yet run from a clean clone.** It passed end to end from the working
   copy on 2026-12-21 (table above). The clean-clone run is the only open L00 exit item.
6. **The `generate` step has almost no time margin on this machine.** The 2026-12-21 run took
   59.5 s against the 60 s budget, while earlier runs took 35.6–47.6 s. Light concurrent work
   ran on the machine at the same time (file reads, one `lp-chaos --help`), so the cause is not
   proven. Run the clean-clone gate on an otherwise idle machine. If it exceeds 60 s, profile
   before changing anything (plan Task 14 rule); the budget is not to be raised quietly.
7. **Fixed: the gate report set `detail` on passing steps.** The 2026-12-21 report (written
   before the fix) shows the passing `determinism` step with `"detail": "the two runs differ"`
   (its hashes are equal) and `check` with `"make check exited 0"`. The verdicts were correct;
   only the text misled. `tools/gates/l00.py` now builds every report row through
   `step_result`, which leaves `detail` empty on a pass, and the check and determinism verdicts
   are pure functions with tests. The next gate run writes the corrected report.

## Next layer

**L01: ingestion and bi-temporal canonical store.** Postgres schemas with `valid_time` /
`system_time`, RLS per tenant, the `audit_hash_chain` table and its triggers (I-3, I-5).
Raw generator files are ingested through Temporal workflows (I-4).
