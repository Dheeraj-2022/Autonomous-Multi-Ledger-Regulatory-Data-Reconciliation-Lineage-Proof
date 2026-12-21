# ADR-0007: L00 scale claims: the generator to 10M rows, oracle verification only as far as measured

- **Status:** Accepted (L00, 2026-12-21; owner decision on plan D2)
- **Plan:** [L00-scale-plan](../plans/L00-scale-plan.md), decision D2 and as-built note B5

## Context

The L00 spec says the chaos generator is "scalable to 10M with `--rows`". The scale plan proves that
on CI, with peak RSS and time measured (`make scale-L00`, `.github/workflows/scale.yml`).

`lp-verify` checks a dataset by running the independent oracle and comparing its breaks with the
manifest. The oracle reads the whole dataset into Python objects before checking
(`oracle/readers.py`: every gateway row, journal line and bank line). Measured on 2026-12-21 with
`tools.scale.child`, its peak RSS is 127,213,568 B at 20K rows and 384,012,288 B at 100K rows. That
is about 3.2 KB per row on about 63 MB fixed, so roughly 3.3 GB at 1M, 6.5 GB at 2M and 32 GB at
10M. A standard GitHub runner for this public repository has 16 GB.

The oracle is the instrument behind the 100 % recall claim. Its value comes from independence (the
A9 import contracts) and from its proven agreement with the hand-written casebook and the ADR-0002
SQL differential. Rewriting it to stream is possible, but it would have to re-establish all of that.

## Options

1. **Stream the oracle now** (by settlement month). Rejected for L00: it rebuilds a proven test
   instrument to extend a claim the spec does not make. The spec's scale claim is about the
   generator.
2. **A larger paid runner** (32–64 GB) for a 10M verify. Rejected for now: recurring cost and org
   billing settings, for no change to what L00 promises.
3. **Limit the claim to what is measured.** Chosen.

## Decision

1. **Generator.** L00 claims the generator scales to **10M rows** in bounded memory: peak RSS
   ≤ 1.5 GiB, and time at most 6/5 of linear against a 1M baseline. The claim holds once a
   `scale-10m` CI run passes with these budgets (plan D1).
2. **Oracle verification.** L00 claims `lp-verify` recall 100 %, 0 missing, extra and mismatched
   **up to the largest row count a CI scale report shows passing**: 1M on every pull request, and
   2M in the weekly job once it passes. STATUS.md states that number with the CI run it comes
   from. Nothing larger is claimed.
3. **No silent extension.** `scale.yml` does not run `--verify` above the claimed size, and a test
   (`test_scale_10m_job_generates_against_a_1m_baseline_without_verify`) keeps it that way.
   Raising the verify size needs a passing CI report at that size and an update to this ADR.
4. **Follow-up, not L00.** A streaming or partitioned oracle is tracked as future work. It is
   needed when a later layer must verify datasets larger than the claimed size.

## Consequences

- The scale story is honest. The generator (what the spec promises) is proven to 10M, and
  verification is proven as far as it has actually run.
- The weekly 2M verify keeps measuring the oracle's memory per row, so the follow-up has real
  numbers when it is planned.
- Reconciliation at production scale is not the oracle's job. L01+ does it in DuckDB/Postgres
  (I-1), with its own scale tests.
