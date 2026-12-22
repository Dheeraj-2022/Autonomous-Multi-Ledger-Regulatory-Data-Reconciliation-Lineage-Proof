# L00 scale proof: 1M–10M rows, measured on CI — plan

**Status:** APPROVED 2026-12-21. Push to GitHub (D6) still needs its own explicit go-ahead.
**Scope owner decision (2026-12-21):** "1 to 1 million" means **rows**, proven up to the spec's
10M. Concurrent users, tenants and auth are not L00 capabilities (see §9).
**Closes:** STATUS known gap 2 ("the spec's 'scalable to 10M rows' is not demonstrated yet").

---

## 0. Restatement (CLAUDE.md §5.2)

1. Prove with measured numbers, not argument, that `lp-chaos` generates 1M and 10M rows in
   **bounded process memory** and roughly linear time, and that `lp-verify` stays exact at 1M.
2. Run the heavy runs on GitHub-hosted Linux runners, never on the owner's laptop (standing
   feedback), with a machine-readable report per run uploaded as a CI artifact.
3. Change no generator, oracle or production behaviour unless a measurement forces it, and if
   one does, stop and come back with the numbers and options first (§2 D2).

### Invariants and engineering-law items touched

| Item | How this work touches it | Guard |
|---|---|---|
| I-1 deterministic math | No money math is added. The harness compares integers (bytes, rows, ms). | Ratios use `int`/`fractions.Fraction`, never `float`; semgrep float-ban already covers `tools/`. |
| I-2 no model-to-DB writes | No agents, no DB. The harness only spawns the existing CLIs. | Existing import contracts unchanged; `tools` may import `ledgerproof.testing` as the gate does. |
| I-3 bi-temporal | Not touched. Datasets are immutable, content-hashed files. | — |
| I-4 durable state | Not a business process; a CI measurement. No Temporal. | — |
| I-5 auditability | `run.json` content hashes are produced exactly as today, at every size. | The 1M determinism check compares `tree_sha256` of two runs. |
| Engineering law: no new dependency | Peak RSS is read with the **stdlib** (`resource` on Linux, `ctypes` + `GetProcessMemoryInfo` on Windows). No `psutil`. | `uv.lock` / `pnpm-lock.yaml` unchanged (diff check in review). |
| Engineering law: never weaken a test | The existing `test_chaos_1m_rows_peak_memory_bounded` (tracemalloc < 1 GiB) is **kept unchanged**. The new RSS budgets are added beside it. | — |

---

## 1. What exists today (inspected 2026-12-21)

| Fact | Evidence |
|---|---|
| `--rows` has no upper cap. | No `max_rows`/limit in `libs/testing/src`. |
| The generator streams. `_write_ledgers` loops day by day and hands each day to the MT940, bank CSV and GL writers. Only pending settlements, break labels (≈ 0.5 % of rows) and ≈ 35K batch plans at 10M are held. | `chaos_generator/run.py:214-236`, `run.py:258-302` |
| **The oracle does not stream.** `read_dataset` materialises every gateway row (`dict[str, GatewayRow]`), every journal with its lines, and every bank line before `run_checks`. Memory therefore grows linearly with rows. | `oracle/readers.py:26-36`, `oracle/gateway.py:60-61`, `oracle/journals.py:89-112` |
| Existing slow tests: 1M generate, tracemalloc peak < 1 GiB, `--evidence none` (never run); oracle 100K rows < 30 s. `make test-slow` runs them. No CI job runs `-m slow`. | `libs/testing/tests/test_chaos_scale.py`, `test_oracle_cli.py:126`, `.github/workflows/ci.yml` |
| `tracemalloc` counts Python-heap allocations only, not Arrow/pyarrow native buffers, so it can understate real memory. | stdlib docs; pyarrow allocates through its own memory pool |
| On disk, 100K rows with evidence is 91.6 MiB: ledgers 46.9 MiB (≈ 492 bytes/row), evidence 44.2 MiB, manifest 0.3 MiB. So 10M is about **4.6 GiB of ledgers** without evidence, and about 9 GiB with it. | `out/chaos/seed-42-rows-100000` measured 2026-12-21 |
| Standard GitHub Linux runner: **16 GB RAM / 4 vCPU** for public repos, **7 GB / 2 vCPU** for private repos, about 14 GB free SSD. This repo's visibility decides which applies. | GitHub-hosted runner docs; recorded per run (§3) |

---

## 2. Decisions that need your approval (recommendation first)

| # | Decision | Recommendation and why |
|---|---|---|
| **D1** | **What "proven" means** (budgets fixed *before* measuring) | **Generate.** Exit 0 at 1M and 10M. Peak RSS ≤ **1.5 GiB** at both sizes (bounded, not growing with rows). `elapsed(10M) ≤ 12 × elapsed(1M)`, measured in the same job (roughly linear). **Verify 1M.** Recall 100 %, missing 0, extra 0, mismatched 0, with peak RSS recorded. **Determinism 1M.** Two runs give the same `tree_sha256`. Every number goes in the report. |
| **D2** | **`lp-verify` at 10M** | **Measure first, then decide with you.** The CI job runs verify at 1M, 2M and 5M and records peak RSS per row. If extrapolating to 10M fits the runner, the 10M job runs verify too. If it doesn't, I **stop and report** with the curve and these options: (a) stream the oracle by settlement month (a real rewrite of an independent test instrument; it must re-prove ADR-0002 casebook agreement and keep the A9 independence contracts), (b) a larger runner, (c) an ADR that limits the verify claim to the largest measured size. I'm not rewriting the oracle up front: the L00 plan's Task 14 rule is no optimisation without evidence, and the oracle's correctness was expensive to establish. |
| **D3** | **Where and when it runs** | **New workflow `.github/workflows/scale.yml`.** Job `scale-1m` runs on every `pull_request` and in parallel with `ci`, so it doesn't lengthen the gate path; it also runs `make test-slow`. Job `scale-10m` runs on `workflow_dispatch` and a weekly `schedule`, because at roughly 30–60 min it is too slow for every PR. The same security properties as `ci.yml` apply: SHA-pinned actions, read-only token, no secrets, `persist-credentials: false`, pinned runner image, and timeouts of 60 and 240 min. |
| **D4** | **Evidence documents at scale** | **`--evidence none` for 1M and 10M**, as the existing 1M test already does. Evidence volume grows with breaks, not with ledger memory, and at 10M it would roughly double disk use (≈ 9 GB of ≈ 14 GB). Evidence at 100K stays proven by `gate-L00`. Recorded as a known limit in STATUS. |
| **D5** | **How peak memory is measured** | **In-process, stdlib only.** A small runner, `python -m tools.scale.child <cli> -- <args>`, calls the CLI's `main()` in-process. At exit it writes its own peak RSS to a JSON file: `resource.getrusage(RUSAGE_SELF).ru_maxrss` (KiB) on Linux, `PeakWorkingSetSize` on Windows. Pool workers are counted on Linux through `RUSAGE_CHILDREN`. Cross-platform, so the tests run everywhere, with no skips (the no-skip semgrep rule applies). |
| **D6** | **Branch and push** | `feat/L00-scale`, created from `feat/L00-workbench` after the gate/STATUS commit. One Conventional Commit per slice. CI is the only place the 1M and 10M evidence can come from, so this plan **needs your go-ahead to push**. Nothing is pushed without it. |

---

## 3. Data contract: `scale-report.v1`

Written to `out/scale/L00-scale-<rows>.json` and uploaded as a CI artifact. Its JSON Schema
sits beside the code, and a test validates every report against it.

```json
{
  "schema_version": "scale-report.v1",
  "head": "<git sha>",
  "runner": {"os": "Linux", "cpu_count": 4, "mem_total_bytes": 0, "disk_free_bytes": 0},
  "rows": 10000000,
  "budgets": {"generate_peak_rss_bytes": 1610612736, "linear_time_factor": 12},
  "steps": [
    {"name": "generate|verify|determinism", "argv": ["..."], "exit_code": 0,
     "elapsed_ms": 0, "peak_rss_bytes": 0, "numbers": {"recall": "100.0", "missing": 0}}
  ],
  "result": "PASS|FAIL",
  "failed_checks": ["generate_peak_rss_over_budget"]
}
```

Integers only for bytes and milliseconds. `recall` stays the exact string `lp-verify` prints,
parsed with the gate's existing `check_verify`, which this plan reuses rather than copies.

---

## 4. Files

| File | Purpose |
|---|---|
| `tools/scale/__init__.py`, `tools/scale/__main__.py` | `python -m tools.scale run --rows N [--verify] [--determinism] [--baseline-rows M] --out DIR --report PATH` |
| `tools/scale/core.py` | Pure logic: budgets, the verdict (`evaluate(steps, budgets) -> list[str]`), the disk pre-flight (`need_bytes(rows)` from the measured ≈ 492 bytes/row ledger density × 1.25 margin), the report builder. Fully unit-tested. |
| `tools/scale/child.py` | The in-process child runner (D5). Its RSS readers are split per platform. |
| `tools/scale/scale-report.v1.schema.json` | The §3 contract. |
| `tools/tests/test_tools_scale.py` | Unit tests (§5). |
| `tools/tests/test_tools_ci.py` | Extended: `scale.yml` must meet the same workflow properties as `ci.yml`. |
| `.github/workflows/scale.yml` | D3. |
| `Makefile` | `scale-L00` target: `$(UV) python -m tools.scale run $(SCALE_ARGS)`. Its help text says CI only. |
| `docs/STATUS.md` | Gap 2 is rewritten from the CI artifacts, with run URLs and dates, only after the runs exist. |
| `docs/adr/0007-*.md` | Only if D2 ends in option (c), or another hard-to-reverse choice. |

Nothing changes under `libs/`, `services/` or `apps/`. If a measurement shows a generator or
oracle change is needed, that's a stop point (D2), not an in-plan edit.

---

## 5. Test list (written first, per slice)

**Slice 1: pure core** (`test_tools_scale.py`)
- `test_verdict_pass_within_budgets`
- `test_verdict_fails_generate_rss_over_budget`
- `test_verdict_fails_superlinear_time` (exactly 12× passes; 12× + 1 ms fails)
- `test_verdict_fails_verify_not_exact` (reuses `tools.gates.l00.check_verify`)
- `test_verdict_fails_determinism_tree_hash_differs`
- `test_verdict_fails_nonzero_exit_or_missing_rss`
- `test_ratio_math_has_no_float` (the budgets and ratio are `int`/`Fraction`; a Hypothesis property over random `elapsed_ms`)
- `test_disk_preflight_refuses_when_free_space_short` (`disk_usage` injected; exit 2 with a clear message, before any write)
- `test_report_validates_against_schema` and `test_report_rejects_float_bytes`

**Slice 2: the child runner**
- `test_child_reports_positive_peak_rss_for_this_platform` (runs a tiny in-process callable on Windows and on Linux, no skips)
- `test_child_propagates_cli_exit_code`
- `test_child_writes_report_even_when_cli_raises`

**Slice 3: CLI and end-to-end smoke** (small and fast, so it's safe to run locally)
- `test_scale_run_20k_generate_verify_determinism_pass`: the real `lp-chaos` and `lp-verify` at 20K rows through the harness, a few seconds long
- `test_scale_run_refuses_nonempty_out_without_force`

**Slice 4: CI** (`test_tools_ci.py`)
- `test_scale_workflow_actions_sha_pinned`, `..._token_read_only`, `..._no_secrets`,
  `..._timeouts_set`, `..._triggers` (1M on `pull_request`; 10M only on `workflow_dispatch` and
  `schedule`), `..._uploads_reports_always`

Coverage: new `tools/scale` code ≥ 90 % lines. It isn't a money, hash or policy path, but
`core.py` aims for 100 %.

---

## 6. Gate commands (exact)

Local, all of them short (well under a minute):

```
uv run --frozen pytest tools/tests/test_tools_scale.py tools/tests/test_tools_ci.py -v
uv run --frozen python -m tools.scale run --rows 20000 --verify --determinism --out out/scale/smoke --report out/scale/L00-scale-20000.json
make check
```

CI only, never on the laptop:

```
# scale.yml / scale-1m   (pull_request)
make test-slow
make scale-L00 SCALE_ARGS="--rows 1000000 --verify --determinism --out out/scale/1m --report out/scale/L00-scale-1000000.json"
make scale-L00 SCALE_ARGS="--rows 2000000 --verify --out out/scale/2m --report out/scale/L00-scale-2000000.json"

# scale.yml / scale-10m  (workflow_dispatch, weekly schedule)
make scale-L00 SCALE_ARGS="--rows 10000000 --baseline-rows 1000000 --out out/scale/10m --report out/scale/L00-scale-10000000.json"
#   plus --verify at 5M, and at 10M only if D2's measurement allows it
```

Each dataset is deleted after its step to keep disk use under the runner's limit. The reports are kept.

---

## 7. Slices and commits

1. `test(tools): scale verdict, budgets and report contract` + `feat(tools): scale core`
2. `feat(tools): in-process child runner with stdlib peak RSS`
3. `feat(tools): lp scale CLI and make scale-L00`
4. `ci: scale workflow (1M on PRs, 10M on dispatch and weekly)`
5. *After the CI runs exist:* `docs(status): L00 scale evidence at 1M and 10M` (numbers copied from the artifacts, with run URLs)

`make check` runs after every slice. Per owner preference there is no co-author trailer.

---

## 8. Risks

| # | Risk | Mitigation |
|---|---|---|
| R1 | The oracle's peak RSS at 10M exceeds the runner, which is likely on a 7 GB private runner. | D2: measure 1M, 2M and 5M first. If it won't fit, stop and report with the curve and options. |
| R2 | The repo is private: 2 vCPU / 7 GB, slower, and CI minutes are billed. | The report records the runner spec. 10M runs weekly or on demand, not on every PR. |
| R3 | Disk at 10M (≈ 4.7 GB plus Python/pnpm caches). | The pre-flight refuses before writing. Determinism isn't repeated at 10M, since two copies would be ≈ 9.4 GB; it's proven at 1M. |
| R4 | The RSS budget of 1.5 GiB turns out wrong for the generator. | It's fixed before measuring (D1). If it fails, that's a finding to report, not a number to raise quietly. Changing it needs your approval. |
| R5 | First-ever CI run (STATUS gap 3), so unrelated CI breakage may block this. | `scale.yml` is independent of `ci.yml`, so its result stands alone. |
| R6 | Windows peak RSS excludes evidence-pool child processes. | Scale runs use `--evidence none` (D4). This is documented in `child.py`. |

---

## 9. Out of scope, and why

- **Concurrent users, tenants, auth, horizontal scaling.** L00 has no users: the API is a
  single-operator, loopback, read-only tool (ADR-0006). Multi-tenant scale arrives with L01's
  Postgres RLS and the services, and gets load-tested there.
- **Evidence documents beyond 100K rows** (D4).
- **Optimising the generator or oracle.** Only if a measurement demands it, after a stop and report.
- **`make gate-L00`.** Unchanged. Scale evidence is a separate, CI-run proof that closes gap 2.

## 10. New dependencies

None.

---

## 11. As built (2026-12-21)

Commits `3d6131e` (core), `b272838` (child runner), `2641070` (CLI and `make scale-L00`),
`35eee70` (`scale.yml`). Where the build differs from the plan above:

| # | Plan said | Built | Why |
|---|---|---|---|
| B1 | "semgrep float-ban already covers `tools/`" | Wrong: the rule scans `**/src/**/*.py` only. `test_scale_package_has_no_float` (AST) guards `tools/scale`: no float literal or `float` name anywhere, and no true division in `core.py`. | Correct the claim; keep the guarantee. |
| B2 | No `--config` option | `--config PATH`, recorded in the report (default `config/generator/default.v1.yaml`). | The default config refuses fewer than ~20K rows (`settlement_lag_cross_month` needs 6 eligible targets at 5K), so the in-suite smoke test uses the API tests' small config at 2,500 rows. 20K with the default config was run separately through `make scale-L00`. |
| B3 | `scale-1m` also verifies 2M; 5M verify in `scale-10m`; timeouts 60/240 min | `scale-1m`: `make test-slow` + 1M only. `scale-10m`: 10M generate against the 1M baseline, then 2M verify. 5M verify is not run. Timeouts 90/300 min. | Keep PR runs to the D1 claims. 20K generate takes 7.5 s locally, so 10M generate alone is about an hour. See B5 for why 5M verify would only re-prove an out-of-memory failure. |
| B4 | Files listed in section 4 | Plus `tools/scale/run.py` (orchestration and `RealOps`); `__main__.py` only calls it. | Keeps the orchestration testable with a fake `Ops`. |
| B5 | D2: measure 1M, 2M, 5M on CI first | Early local measurement (Windows, `tools.scale.child`). `lp-verify` peak RSS is 127,213,568 B at 20K rows and 384,012,288 B at 100K, about **3,210 B per row** on ≈ 63 MB fixed. Extrapolated: 1M ≈ 3.3 GB, 2M ≈ 6.5 GB, 5M ≈ 16 GB, **10M ≈ 32 GB**. The generator stays flat: 68,788,224 B at 20K. | Two points on one OS is an estimate, not proof. CI's 1M and 2M reports confirm or correct it. Even so, verify at 10M will not fit a standard runner with today's oracle. **D2 is now the owner's decision** (options a/b/c in section 2). |

Local evidence: `make scale-L00 SCALE_ARGS="--rows 20000 --verify --determinism --force --out
out/scale/smoke --report out/scale/L00-scale-20000.json"` gave PASS: generate 9,750 ms /
68,788,224 B; verify recall 100.0 %, 4,203 ms / 127,213,568 B; determinism equal hashes,
9,640 ms / 68,460,544 B. The Linux RSS path was exercised in a `python:3.12-slim` container
(89,985,024 B peak for a 64 MiB allocation).

**D2 decided (owner, 2026-12-21):** limit the verify claim to what CI measures, recorded in
[ADR-0007](../adr/0007-l00-scale-claims.md). The repository is public, so runners have 16 GB.

**Still open:** the CI runs themselves. They need a push (D6), and then their reports replace
the extrapolations above in STATUS.md.
