# L00 brief (verbatim, as supplied 2026-12-13)

LAYER 0 - FOUNDATION & GOLDEN SANDBOX
Context: empty repo + CLAUDE.md. Follow CLAUDE.md section 5 (plan first, then
STOP).
GOAL
A monorepo where `make up` boots the full local stack, CI enforces the
engineering law from
day one, and a seeded chaos generator produces multi-ledger data with known,
labelled breaks.
BUILD
1. Monorepo skeleton exactly per CLAUDE.md section 4. Python 3.12, uv
workspaces, one lockfile.
 pnpm for apps/workbench. Makefile targets: up, down, check, test, gateL00, fmt.
2. infra/compose/docker-compose.yml: Postgres 16 + pgvector, Temporal (+ UI),
MinIO,
 Langfuse v3 (+ its ClickHouse/Redis deps), OTel Collector. Healthchecks on
all. Pinned
 image digests, not tags.
3. CI (GitHub Actions): lint, mypy --strict, tests, the float-ban rule,
import-linter
 contracts (agents may not import DB drivers - start the contract now,
empty package OK),
 secret scan (gitleaks), dependency audit, and a job that boots compose and
runs gate-L00.
4. infra/terraform: module skeletons only (network, postgres, object-store,
k8s, kms) with
 variables + README. No apply.
5. libs/core: `Money` value object (Decimal + ISO-4217 currency, refuses
float, refuses
 cross-currency arithmetic), currency minor-unit table, `canonical_bytes()`
(RFC 8785),
 `sha256_hex()`, UUIDv7, a `Clock` interface (no direct datetime.now() in
domain code).
6. libs/testing/chaos_generator: deterministic from `--seed`.
 - Ledgers: payment GATEWAY (CSV, txn-level incl. MDR fee + GST), BANK
(MT940 AND CSV
 variants, settlement-batch level), ERP GL (journal lines). 100K gateway
txns default,
scalable to 10M with `--rows`.
 - Realistic shape: settlement batches of 50-2000 txns, T+1..T+3
settlement, MDR 1.5-2.5%,
 GST 18% on MDR, multi-currency (INR, USD, EUR, AED) with FX snapshots,
weekends/holidays.
 - Inject exactly 12 break SUB-TYPES, each mapped to one of the 7
categories (C-1):
 settlement_lag_T+2, settlement_lag_cross_month,
mdr_rate_change_unannounced,
 gst_rounding, fx_spread_beyond_tolerance, fx_snapshot_mismatch,
duplicate_gl_posting,
 duplicate_bank_line, missing_gl_leg, missing_bank_leg,
partial_refund_netted,
 unexplained_amount_delta. Injection rate configurable (default 0.5%).
 - Writes a GROUND-TRUTH manifest (parquet): every injected break with subtype, category,
 involved row refs per ledger, expected delta, expected root cause text.
 - Unstructured evidence: per break, synthetic PDF invoices / bank advices
/ debit notes
 (reportlab, multi-page, text + one scanned-image variant) and .eml email
threads, with
 the facts that explain the break placed on a known page/line. 10% of
documents are
 decoys (similar counterparty, wrong amount).
 - 5% of documents carry PROMPT-INJECTION payloads (hidden white text,
footers, email
 signatures) for the Layer 9 red-team suite. Labelled in the manifest.
7. evals/golden: 100 breaks sampled across all 12 sub-types (min 6 each)
with: ground-truth
 category, root cause, required citations (doc_id, page, text span),
expected proposed_action,
 expected Cedar verdict. Stored as versioned JSONL + a README on how labels
were derived.
8. A reference "oracle" matcher in plain Python (slow, obviously correct)
used ONLY in tests
 to cross-check the real engine in Layer 3.
TESTS (write first)
- Generator determinism: same seed -> byte-identical outputs (hash the output
dir).
- Manifest completeness: every injected break is recoverable by the oracle
matcher; zero
 unlabelled breaks exist (oracle finds exactly the manifest set, no more, no
less).
- Money: Hypothesis tests (associativity of add in same currency, float
rejected, cross-currency
rejected, round-trip canonical serialization).
- canonical_bytes: RFC 8785 test vectors.
EXIT GATE (`make gate-L00`)
- From a clean clone: `make up` healthy in < 3 min; `make check` green.
- `generate --seed 42 --rows 100000` < 60s; oracle detects 100% of injected
breaks, 0 extra.
- Golden set validates against its JSON Schema; 12/12 sub-types represented.
OUT OF SCOPE: any production service code, UI, LLM calls.
