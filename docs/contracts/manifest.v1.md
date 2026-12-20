# Contract: ground-truth manifest, version 1

The chaos generator writes what it injected to `manifest/`. Only test tooling reads it:
`lp-verify` compares it with the oracle's result, and the golden-set builder takes its
labels from it. Reconcilers never read it (amendment A9).

## 1. `manifest/breaks.parquet`

Zstd-compressed parquet, one row per injected break, sorted by `break_id`. Money is
`decimal128(38, 10)`. A run with `injection_rate` 0 writes the file with no rows.

The first group of columns is what a reconciler that follows
[ADR-0002](../adr/0002-break-taxonomy-semantics.md) must report. `lp-verify` compares each
of them.

| Column | Type | Meaning |
|---|---|---|
| `break_key` | string | `TXN:<gateway_txn_id>` or `BATCH:<batch_id>` (ADR section 1). Unique. |
| `key_kind` | string | `TXN` or `BATCH`. |
| `category`, `subtype` | string | The injected sub-type and its category (ADR section 5). |
| `batch_id` | string, null | The batch of the key (ADR 4.3). |
| `valid_date` | date32 | Business date (`TXN`) or expected settlement date (`BATCH`). |
| `gateway_txn_ids`, `bank_line_refs`, `gl_line_refs` | list of string | The key's footprint (ADR 4.2), sorted. GL refs are `journal_id:line_no`. |
| `delta_amount`, `delta_currency` | decimal, string, both null for a lag | The delta of ADR section 5. |
| `delta_days` | int32, null | Lags only. |
| `fx_snapshot_id` | string, null | `fx_snapshot_mismatch` only: the snapshot the ERP used. |
| `contributing_findings` | list of struct | ADR 4.1 and G5: `check_id`, `category`, `subtype`, `delta_amount`, `delta_currency`, `delta_days`, `fx_snapshot_id`. Winner first. |

The second group describes the injection.

| Column | Type | Meaning |
|---|---|---|
| `break_id` | string | `gt-NNNNNN`, numbered from 1 in `break_key` order. |
| `exposure_amount`, `exposure_currency` | decimal, string | The value at stake: the row's gross (`TXN`) or the batch's net (`BATCH`). Never null, also for a lag (amendment A7). |
| `touched_refs` | list of string | Every gateway row, bank line and journal id the break touches, sorted. For a batch-level break this includes all rows of the batch and, for a netted refund, its row and journal. No ref occurs in two breaks (amendment A2). |
| `root_cause_text` | string | One or two sentences that explain the break. |
| `injection_params` | string | The injection's parameters as canonical JSON; amounts and rates are strings. |
| `evidence_doc_ids` | list of string | Every document filed with the break, decoys included, sorted. Empty when the run has no evidence. Rows of `manifest/documents.parquet` ([evidence.v1](evidence.v1.md)). |

## 2. `manifest/summary.json`

Canonical JSON. Rates are decimal strings with 6 places, rounded half-even (amendment A3).

| Key | Meaning |
|---|---|
| `break_events` | Rows of `breaks.parquet`. |
| `gateway_rows` | Rows in all gateway files. |
| `event_rate` | `break_events / gateway_rows`. This is the "0.5 %" of the brief. |
| `gateway_rows_touched`, `rows_touched_rate` | Distinct gateway rows in any `touched_refs`, and their share of `gateway_rows`. |
| `batches_total` | Settlement batches. |
| `batches_broken`, `broken_batch_fraction` | Batches with a batch-level break, and their share. |
| `per_subtype` | Breaks per sub-type, all 12 listed. |

## 3. Versioning

Any change to a column, type, order or meaning is a new contract version.
