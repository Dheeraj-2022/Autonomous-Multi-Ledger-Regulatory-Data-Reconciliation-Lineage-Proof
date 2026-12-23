# ADR-0008: Layer 01 language split, first source and layer numbers

- **Status:** Accepted (L01, 2026-12-23)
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
- Older text in the repository may still use the earlier layer numbers. This table wins.
