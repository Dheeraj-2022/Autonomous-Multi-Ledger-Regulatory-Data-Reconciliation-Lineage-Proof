# ADR-0008: Layer 01 language split, first source and layer numbers

- **Status:** Accepted (L01, 2026-12-23). Task 12 ran on 2026-12-30: **Rust is not kept**
  (rule 3 failed); see [Task 12 result](#task-12-result-2026-12-30).
- **Deciders:** project owner (design and plan approval), principal engineer
- **Plan:** [L01-plan](../plans/L01-plan.md), decisions P1 to P4 and Task 12; [design](../layer-01/design.md)

## Context

The [Layer 01 brief](../plans/L01-spec.md) asks for Rust. The constitution names Python and
TypeScript. The owner's condition is to use Rust only where it helps the application and runs
faster than Python.

Most of Layer 01 waits on source databases, object storage and Postgres, and the vendors publish
their own Python drivers. The exception is the record core: decoding, committing and hashing each
record. That is pure CPU work. In Python it costs 71 microseconds per 200-byte record (measured
on Python 3.12.13, i5-11320H). The speed of a Rust version has not been measured.

## Options

1. **Rust for all of Layer 01.** Rejected: it adds a second language to work that is limited by
   the network and the database, and fails the owner's condition.
2. **Python only.** Rejected as a fixed choice: it never tests whether the one CPU-bound part
   would be faster in Rust.
3. **Python, with Rust allowed to replace the record core after winning a benchmark.** Chosen.

## Decision

### Language (P1)

Layer 01 is Python, and Python is the default. A Python record core is written first and sits
behind a process boundary. `lp-api`, the generator and `lp-verify` stay in Python.

### The Task 12 rule

Rust replaces the Python record core only if all three hold:

1. output is identical: every byte, reason codes included;
2. the record core is at least 5 times faster per core;
3. a whole capture is at least 1.5 times faster.

If any one fails, the Rust crate is deleted, the Python record core ships, and this ADR records
the result. When the benchmark runs, its numbers, hardware and data volume are recorded here.

If Rust is kept, it lives only in `services/ingestion/record-core`, with `forbid(unsafe_code)`,
clippy warnings as errors, `f32` and `f64` disallowed, `cargo audit` and `cargo deny`.

### Task 12 result (2026-12-30)

**Verdict: rules 1 and 2 pass, rule 3 fails. The Python record core ships; the Rust crate is
deleted.** The candidate is kept in history at commit `55618de`
(`services/ingestion/record-core`, its parity test and the benchmark).

What was compared. The Rust candidate, `lpi-record-core`, replaced the decoder child
(`decode/worker.py`): the same stdin/stdout protocol, spawned by the same `ProcessRecordCore`
with an empty environment and a memory limit. `commit` was not ported. It stays in the parent
because the batch key `K_batch` must never reach the child. Rules 2 and 3 compare the Rust
child with the Python child. The in-process `ReferenceRecordCore` is shown alongside it, but
it is not the bar.

**Hardware and software.** A laptop: Intel Core i5-11320H (4 cores, 8 threads), Windows 11
10.0.26300, Python 3.12.13. The L01 stack (Postgres 16, MinIO, Temporal) ran in Docker Desktop
on the same machine. Rust 1.100.1 ran in the digest-pinned container; the binary was
cross-built for `x86_64-pc-windows-gnu` with LTO and `panic = abort`.

| Rule | Data volume | Result | Verdict |
|---|---|---|---|
| 1. identical output | All of Task 4's decode and framing vectors (94 cases, including 100,000-record chunks), every malformed request and exit code, and 10,000 Hypothesis requests (random contracts, cells and junk tails) | Every reply byte and exit code equal. One difference was found and fixed first: contract `version: 0` was accepted | **PASS** |
| 2. ≥ 5× per core | 100,000 synthetic SIM-GL records (13,646,118 request bytes) in ten 10,000-record chunks; five runs, alternating which core went first | Median, spread in brackets: Python child 13,469 ms (3,734); **Rust child 516 ms (188)**; in-process reference 4,328 ms (1,968). Every reply identical | **PASS: 26.10×** (8.39× the in-process core) |
| 3. ≥ 1.5× whole capture | 20,000-line SIM-GL close (bank simulator, seed 7) from the PostgreSQL source to `COMPLETE`; five sets of one capture per core, order rotating | Median wall: Python child 14,344 ms, **Rust child 10,719 ms**, in-process reference 11,250 ms | **FAIL: 1.34×** |

Why rule 3 cannot pass by changing the decoder. In every capture set the Python child's
decode took 26–31 % of the capture's wall time: 3,484–4,390 ms of 13,328–15,516 ms. So even a
decoder that took no time at all would make a capture at most 1.35–1.44× faster (Amdahl). The
remaining ~10 s per 20,000 records is commit (about 2 s, which stays in the parent), source
reads, encrypted landing in object storage, and Postgres state. The Rust decoder removes about
3.6 s of that. The five sets' own ratios were 1.43, 1.40, 1.30, 1.44 and 1.17. A first, single
set gave 1.49×, but the time outside the core varied by up to 4 s between captures. That is
why the rule was judged on medians. Before building, a measurement had predicted 1.34×
(`out/gates/l01-capture-share.log`), and the owner chose to build and measure anyway.

What the result does show. The Python child costs about 3 s per 20,000-record capture more
than the in-process core (11,250 vs 14,344 ms). Most of that is starting an interpreter and
importing pyarrow for each 10,000-record chunk. Making that start-up cheaper, with fewer and
larger chunks or a warm child, gains about as much as Rust did, with no second language. That
is follow-up work, not part of this decision.

**When to reopen.** Only with a profile showing the decoder at 35 % or more of a capture's wall
time on the capture path in use: with a 26× decoder, that share is what rule 3 needs. Any new
candidate must pass the same three rules again.

**Proposed performance targets** (the brief, "Performance"). These come from the figures above,
on the hardware above. They are proposals for the owner, to be re-measured on CI hardware in
Phase 2 before they become gates:

| Measure | Measured (laptop above) | Proposed target |
|---|---|---|
| Capture throughput, SIM-GL-shaped records, one worker | 1,390 records/s (Python child, median 14.3 s per 20,000); 1,780 records/s in-process | ≥ 1,000 records/s per worker; alarm if a median falls 20 % below the recorded baseline |
| Close to sealed | The 20,000-line gate slice ran in 27 s, including source load, the durable workflow to `SEALED`, export and two `lpi-verify` runs | A 20,000-line close `SEALED` within 60 s of the workflow starting; 100,000 lines within 5 minutes (not yet measured) |
| Source load | One read-only session per object, pinned to the cut by the keeper transaction (lifetime 600 s); pages of at most 10,000 records; no writes | At most one session per object; the cut held no longer than its configured lifetime; no source write, ever |

### Rust toolchain (P4)

Approved by the owner on 2026-12-23, **for the Task 12 benchmark only**: Rust 1.100.1 in a
digest-pinned container. Nothing is installed on Windows.

### First source (P3)

Decided by the owner on 2026-12-23: **Phase 1 uses PostgreSQL** (Task 8). The Oracle Database
Free image is not used and its licence is not accepted. No Oracle driver is a dependency.

As a result, **Phase 1 does not prove an Oracle cut or Oracle number handling.** An Oracle
connector remains a Phase 5 candidate that needs its own decision. Task 12 compares record cores
and does not depend on the source.

### Layer numbers

The brief's numbers are adopted:

| Layer | Owns |
|---|---|
| 01 | Source connectivity and trusted ingestion |
| 02 | Canonical model and lineage graph |
| 03 | Reconciliation and break triage |
| 04 | Evidence and document intelligence |
| 05 | Policy and human approval |
| 06 | Posting and audit |

The bi-temporal canonical store is therefore Layer 02 work, and the end of the
[ADR-0006](0006-l00-workbench-read-only-api.md) exemption moves with it.

## Consequences

- The constitution is amended: section 0 allows Rust for the Layer 01 record core only, and
  section 4 lists `services/ingestion/record-core` and the layer numbers.
- The manifest records which record core produced a snapshot.
- While Task 12 is open, the process protocol between the capture code and the record core has to
  stay language-neutral.
- After Task 12 (2026-12-30): the protocol stays language-neutral, so a later candidate can be
  measured the same way. `tools/bench_record_core.py` stays as the benchmark. The Rust crate,
  its parity test and the `record_core_rust` marker are removed; the Rust 1.100.1 toolchain
  approval (P4) is used up. The local toolchain image `ledgerproof-rust-toolchain:1` and the
  volume `ledgerproof-cargo-registry` are the owner's to remove.
- Older text in the repository may still use the earlier layer numbers. This table wins.
