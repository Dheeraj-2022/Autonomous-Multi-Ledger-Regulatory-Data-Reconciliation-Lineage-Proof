# Status

| Layer | Name | State | Plan | Evidence |
|---|---|---|---|---|
| L00 | Foundation & golden sandbox | **Built; exit gate PASS: `make gate-L00` from a clean clone and from the working copy (2026-12-21)** | [L00-plan](plans/L00-plan.md) | below |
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

## L00 exit gate: clean-clone run (fresh GitHub clone, Windows 11, 2026-12-21)

As the spec requires: `git clone` of `feat/L00-workbench` from GitHub at `2ea7422`, into a fresh
directory whose path contains a space and `&`, then `make bootstrap pull gate-L00`. The stack ran
under its own compose project (`COMPOSE_PROJECT_NAME=ledgerproof-cleanclone`), so it started from
empty volumes with freshly generated secrets. Result **PASS**, 8/8 steps, exit 0, gate time
≈ 14.5 min. Every passing step's report row has an empty `detail` (gap 7 fix). The report and log
were local, outside the repo, and are quoted here.

| Gate step | Criterion | Result | How it was proven |
|---|---|---|---|
| 0 images | every pinned image present | **PASS** | `make gate-L00`: 11 images, 1.0 s |
| 1 stack | healthy < 180 s | **PASS** | `make gate-L00`: healthy in 54.2 s **cold**, on empty volumes |
| 2 check | `make check` green | **PASS** (720.0 s) | `make gate-L00`: import contracts 10 kept, 0 broken; mypy --strict 214 files, no issues; lint, eslint, tsc, semgrep and actionlint clean; pytest **2,947 passed**, 10 deselected (slow/integration), 10 min 4 s; coverage gate OK (strict money/hash/oracle paths 100 %); vitest 16 files / 76 tests; integration 8 passed |
| 3 generate | 100K rows, seed 42, < 60 s | **PASS** | `lp-chaos generate --seed 42 --rows 100000 --force`: 38.8 s with evidence, on an idle machine |
| 4 verify | recall 100 %, 0 missing/extra/mismatched | **PASS** | `lp-verify --dataset out/chaos/seed-42-rows-100000`: recall 100.0 %, missing 0, extra 0, mismatched 0; 15.4 s |
| 5 determinism | second run, same tree hash | **PASS** | second generate into `out/chaos/seed-42-rows-100000-again`: both `tree_sha256` = `fc92356f…74acd72`, the same hash as the working-copy run |
| 6 golden validate | 100 records, 12/12 | **PASS** | `lp-golden validate evals/golden/v1/golden.jsonl`: 100 records, 12/12 sub-types |
| 7 golden rebuild | byte-equal; dataset_sha256 matches | **PASS** | `lp-golden build` into `out/gates/golden-rebuild`: 0 differing files; `dataset_sha256` `c1345ce5…db60a` = `source_run.json` |

**Also passed from the working copy** (`cc65ceb`, 2026-12-21): 8/8 steps, check 843.9 s with
2,893 tests, generate 59.5 s (gap 6), verify 27.5 s, the same `tree_sha256` and
`dataset_sha256`. That dataset is the one in this machine's `out/chaos/seed-42-rows-100000`.

**Earlier clean-clone attempt (also 2026-12-21, at `ed4534e`): FAIL at step 2.** One test failed
out of 2,947: `test_workflow_files_lists_yaml_and_refuses_none` still expected `ci.yml` to be the
only workflow after `scale.yml` was added. Fixed in `2ea7422`, then the run above passed.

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
3. **CI on GitHub: reviewed 2026-12-22.** Every `ci.yml` run before PR #2 failed. That is
   six runs, 2026-12-13 to 2026-12-20, including the merge of PR #1 into `main` (run
   50605342061). Run 50023546317 (2026-12-17) failed at `float-ban` and `static (ubuntu-24.04)`.
   The other five failed only at `gate-L00`, which always stopped at step 0: the runner's
   BuildKit kept the Dockerfile base images (busybox, otel collector) in its build cache, not in
   the image store. Fixed in `e16b927` (`make pull` now pulls each Dockerfile `FROM` image
   explicitly). On PR #2 at `e16b927` (run 51019487710), **`gate-L00` passed on a GitHub runner
   for the first time** (6 min 45 s), along with static (Ubuntu and Windows), test, float-ban,
   import-contracts, secret-scan and terraform. The only failure was `dependency-audit`:
   pillow 13.0.0 has CVE-2026-137940 and no fixed release. The owner approved a time-boxed waiver
   (`tools/audit-waivers.json`, expires 2027-01-31; `86caf10`). pillow is used only by the
   test-only chaos generator, which never uses the affected `ImageMath`, and a test enforces
   that. **Remove the waiver when pillow ships a fix;** the audit fails on its own once the
   waiver expires or goes stale.
4. **Done: the final whole-branch review (plan A11), 2026-12-19.** Four confirmed findings
   were fixed test-first:
   - a Decimal canonical-form hash collision (`1E-1000000` hashed like `0`; see the
     ADR-0003 amendment);
   - the one-way oracle independence contract (now 9 contracts);
   - break and decoy counts computed in Python's default 28-digit context;
   - CI not using the 1,000-example Hypothesis profile.

   Details are in the plan's Task 16 as-built note. Default-config generator outputs and
   golden v1 are unchanged by these fixes.
5. **Done: `make gate-L00` from a clean clone, 2026-12-21** (table above). This was the last L00
   exit item.
6. **Watch: the `generate` time budget is sensitive to machine load.** The working-copy run took
   59.5 s against the 60 s budget while light work ran alongside it. The clean-clone run on an
   idle machine took 38.8 s, in line with the earlier 35.6–47.6 s. Run the gate on an otherwise
   idle machine. If it ever exceeds 60 s, profile before changing anything (plan Task 14 rule);
   the budget is not to be raised quietly.
7. **Fixed: the gate report set `detail` on passing steps.** The 2026-12-21 report (written
   before the fix) shows the passing `determinism` step with `"detail": "the two runs differ"`
   (its hashes are equal) and `check` with `"make check exited 0"`. The verdicts were correct;
   only the text misled. `tools/gates/l00.py` now builds every report row through
   `step_result`, which leaves `detail` empty on a pass, and the check and determinism verdicts
   are pure functions with tests. Confirmed by the clean-clone report: every passing step's
   `detail` is empty.
8. **The API and workbench cannot show "exit gate passed".** By design (ADR-0006,
   `test_api_status_exit_never_claims_passed`), `exit_gate` is only `pending` or `unrecognized`,
   so now that STATUS.md no longer says "pending", the workbench shows "Exit gate state
   unrecognized" and quotes this file's L00 state word for word. Adding a `passed` state is a
   contract change (OpenAPI snapshot, generated types, UI). It reverses a deliberate guard, so
   it is the owner's call.

## Next layer

**L01: ingestion and bi-temporal canonical store.** Postgres schemas with `valid_time` /
`system_time`, RLS per tenant, the `audit_hash_chain` table and its triggers (I-3, I-5).
Raw generator files are ingested through Temporal workflows (I-4).
