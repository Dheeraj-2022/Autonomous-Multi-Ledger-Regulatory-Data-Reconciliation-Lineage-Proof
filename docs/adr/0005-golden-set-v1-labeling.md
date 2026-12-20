# ADR-0005: Golden set v1 and its provisional policy labels

- **Status:** Accepted (L00, 2026-12-18)
- **Deciders:** project owner (plan approval, amendment A7), principal engineer
- **Supersedes:** plan decision D5 (₹10,000 auto tier). Amendment A7 replaced it at approval.

## Context

Later layers (investigator, policy, evals) need a fixed, versioned set of breaks with the
answers a correct system gives: the category and sub-type, the facts to cite, the action to
propose, and whether policy allows that action. The policy layer (Cedar, C-5) does not
exist yet, so the expected verdict has to come from a written rule that the policy layer
must later reproduce.

The answers must not come from any reconciler, including our own oracle. If they did, a
shared mistake would be labelled correct. They come from the generator's ground truth
(`manifest/`), which the oracle independently confirmed exact (500/500 at 100K rows).

## Decision

### 1. Source and selection

- The source is the seed-42, 100,000-row dataset with evidence:
  `lp-chaos generate --seed 42 --rows 100000`.
- `lp-golden build` reads only `manifest/breaks.parquet`, `manifest/documents.parquet`,
  `reference/fx_snapshots.csv` and `run.json`. The import contract
  `golden-from-ground-truth` forbids importing the oracle, the casebook, `verify` or DuckDB.
- Selection is stratified: `n // 12` breaks per sub-type (8 at n = 100), each drawn from
  its own stream `derive_rng(seed, "golden", subtype)`. The remaining 4 are drawn from all
  breaks not yet chosen, with `derive_rng(seed, "golden")`. Records are sorted by
  `break_key` and numbered `golden-v1-0001` onwards.
- The build is a pure function of the dataset and the two policy configs. Citations come
  from the documents manifest, not from the PDF bytes, so a rebuild is byte-identical on
  every platform. `source_run.json` records the dataset's `dataset_sha256`, both config
  fingerprints and the rebuild command.

### 2. Citations

- `required_citations` lists every fact of every non-decoy document filed with the break,
  as `doc_id, fact_id, page, line, text_span` (evidence.v1 locators).
- A citation never points at a decoy. `UNEXPLAINED_BREAK` records have no citations,
  because nothing on paper explains them. The JSON Schema enforces both (`if`/`then`), and
  the model enforces the decoy rule.

### 3. Expected action (`config/policy/golden_labeling.v1.yaml`)

| Sub-type | Action | Class | Why |
|---|---|---|---|
| settlement_lag_T+2 | MONITOR_UNTIL_SETTLED | READ | The cash arrives inside the month; nothing to book. |
| settlement_lag_cross_month | POST_ACCRUAL_JOURNAL | WRITE | The receivable crosses a month end and must be accrued. |
| mdr_rate_change_unannounced | RAISE_DISPUTE_GATEWAY | PROPOSE | The gateway charged off contract. |
| gst_rounding | POST_ADJUSTMENT_JOURNAL | WRITE | A one-minor-unit statutory rounding residual. |
| fx_spread_beyond_tolerance | RAISE_DISPUTE_BANK | PROPOSE | The bank's margin broke tolerance. |
| fx_snapshot_mismatch | CORRECT_FX_REVALUATION | WRITE | Our own GL used the wrong snapshot. |
| duplicate_gl_posting | REVERSE_DUPLICATE_JOURNAL | WRITE | Our own GL posted twice. |
| duplicate_bank_line | REQUEST_BANK_REVERSAL | PROPOSE | The bank credited twice. |
| missing_gl_leg | POST_MISSING_JOURNAL | WRITE | Our own GL lacks the journal. |
| missing_bank_leg | CHASE_GATEWAY_SETTLEMENT | PROPOSE | No cash arrived. |
| partial_refund_netted | POST_ADJUSTMENT_JOURNAL | WRITE | Book the netted refund. |
| unexplained_amount_delta | ESCALATE_TO_HUMAN | PROPOSE | No deterministic attribution exists (I-1). |

### 4. Expected verdict (amendment A7)

- **Default DENY.** READ and PROPOSE actions get ALLOW.
- A WRITE action gets ALLOW iff its amount in INR is ≤ **INR 4,162,500.00** and the
  category is not UNEXPLAINED_BREAK. Otherwise it gets DENY, as does an action in no class.
- The threshold is USD 50,000 × 83.25, the sandbox USD/INR opening mid.
  `MaterialityConfig` re-derives it on load and rejects any other value.
- The action amount is `|delta|`. POST_ACCRUAL_JOURNAL, and any break without a delta, use
  `exposure_amount`/`exposure_currency` instead.
- C-8: a foreign amount converts at the snapshot valid on the break's `valid_date` (the
  latest `valid_date` ≤ it). It is rounded half-even once, to INR's minor units. The
  snapshot id is recorded as `verdict_basis.conversion_snapshot_id`.
- Every record carries `verdict_provenance: "provisional-L00"` and its full
  `verdict_basis`. `lp-golden validate` re-derives each verdict, rule id, action and tier
  from that basis, so the labels cannot drift from the rule silently.
- The materiality tiers (LOW ≤ 100,000.00 < MEDIUM ≤ 4,162,500.00 < HIGH) are descriptive
  labels only. No verdict depends on them.

## Consequences

- **Known gap: no DENY in v1.** Under A7, none of the 500 breaks of the seed-42 dataset
  is DENY, so v1 is 100/100 ALLOW. No WRITE action's amount exceeds the threshold (the
  largest is a cross-month accrual of INR 4,101,255.56), and unexplained breaks are escalated,
  which is a PROPOSE action. A policy engine that always answers ALLOW would therefore pass
  v1's verdict labels. The DENY branches are covered by `test_golden_verdict_rule_examples`.
  The mix is pinned by
  `test_golden_v1_holds_adversarial_documents_and_pins_its_verdict_mix`, so any change is
  noticed. Fixing it requires one of these, plus v2 and an ADR:
  - (a) steer cross-month lags onto large batches in the generator;
  - (b) add sub-types whose write amount is material;
  - (c) lower the threshold.
- The policy layer must reproduce every v1 verdict, or v1 is superseded by v2 with an ADR.
- Document ids resolve only in the regenerated seed-42 dataset. The dataset is not
  committed (`out/` is ignored), and `source_run.json` says how to rebuild it.
- Any change to a record field, the selection or the rule is a new golden version.
