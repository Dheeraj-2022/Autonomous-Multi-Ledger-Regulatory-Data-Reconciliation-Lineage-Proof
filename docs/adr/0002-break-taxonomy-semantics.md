# ADR-0002: Break semantics: checks, classification and the 12 sub-types

- **Status:** Proposed (L00, 2026-12-13), for review at the A4 checkpoint before Task 11.
  Implements plan section 5.4 with amendments A2, A3 and A4.
- **Deciders:** project owner (plan approval), principal engineer
- **Inputs:** the files of [`docs/contracts/ledger-files.v1.md`](../contracts/ledger-files.v1.md)
  (`ledgers/`, `reference/`) and `run/tolerances.config.yaml`. Nothing else: no evidence
  documents, no manifest, no generator config (A4, A9).

## Context

The chaos generator injects 12 break sub-types into three ledgers. The oracle must find
**exactly** the injected set, no more and no less. Later, the L03 matcher must agree with
the oracle. All three can only agree if "what is a break, what is its key, which category
and sub-type, which records, which delta" is fixed in one place, precisely enough that two
independent implementations give identical answers. This ADR is that place.

Three facts shaped it:

- C-1 has 7 categories, and C-2 orders them when several apply. The 12 sub-types are
  *patterns* inside those categories, and each maps to exactly one category.
- A break must be traceable from structured data alone (A4). A reconciler must never need
  a PDF or an email to *detect* a break; documents explain breaks, they do not reveal them.
- "0 extra" is only meaningful if every possible discrepancy is classified somewhere. So
  the rules are total: a discrepancy that matches no specific rule is still a break,
  `UNEXPLAINED_BREAK`. A file that violates the contract is not a break but an error.

## Decision

### 1. Keys

A break is keyed on one gateway transaction or one settlement batch:

| Key kind | `break_key` | Meaning |
|---|---|---|
| `TXN` | `TXN:<gateway_txn_id>` | one gateway row (or an orphan GL txn-journal reference) |
| `BATCH` | `BATCH:<batch_id>` | one settlement batch (or an orphan bank or GL settlement reference) |

Every finding below carries a key. **Findings that share a key form one break.**

### 2. Contract violations are errors, not breaks

The oracle stops with an error naming the file and record. It never classifies or guesses
when a dataset breaks `ledger-files.v1`:

- headers, value formats or enumerations differ from the contract;
- a journal does not balance;
- a `GATEWAY_TXN` journal is not exactly a `1200` line and a `4000` line with opposite
  amounts;
- a `SETTLEMENT` journal's lines are not bank, `5100`, `1300`, `1200` and an optional
  `7100`/`1999` residual, in that order;
- an MT940 statement's closing is not opening plus its lines, an opening is not the
  previous closing, or a bank CSV running balance does not add up;
- the rows of one batch disagree on merchant, currency, payment method, business date or
  expected settlement date;
- a bank value date is not a business day;
- a gateway row with an empty batch id is not a `REFUND`;
- a bank line names a different merchant than its batch, or a foreign batch's line has an
  `orig_currency` other than the batch currency.

### 3. Checks and findings

Notation: for batch *b*, Σgross, Σmdr, Σgst and Σnet sum its gateway rows (batch currency).
*F(t)* = `round_half_even(gross(t) × mid, 2)`, with the mid of the snapshot valid at the
row's business date (1 for INR). *mid(d)* is the snapshot valid at date *d*: the latest
`valid_date <= d`. *Contract MDR* is `round_half_even(gross × rate-card bps / 10⁴, 2)` with
the rate card's rate on the business date. *Statutory GST* of an MDR *m* is
`round_half_even(m × 1800 / 10⁴, 2)`. The GST rate (18 %) is statutory and fixed here; it is
not a tolerance. "One bank line" or "one journal" means the batch has exactly one.

| Id | Check | Condition | Key | Category / sub-type | delta |
|---|---|---|---|---|---|
| A1 | gateway ↔ GL txn journal | a gateway row has no `GATEWAY_TXN` journal | TXN | MISSING_LEG / `missing_gl_leg` | −gross (row ccy) |
| A2 | 〃 | it has *n* ≥ 2 | TXN | DUPLICATE_POSTING / `duplicate_gl_posting` | (n−1) × gross (row ccy) |
| A3 | 〃 | it has one, and the `1200` amount ≠ gross | TXN | UNEXPLAINED_BREAK / `unexplained_amount_delta` | `1200` amount − gross (row ccy) |
| A4 | 〃 | the one journal's amount is right, but its posting date ≠ business date, its currency ≠ row currency, its `fx_rate`/`fx_snapshot_id` ≠ the snapshot valid at the business date, or its functional amount ≠ F(t) | TXN | UNEXPLAINED_BREAK / `unexplained_amount_delta` | null |
| A5 | 〃 | a `GATEWAY_TXN` journal references no gateway row (orphan) | TXN | UNEXPLAINED_BREAK / `unexplained_amount_delta` | Σ `1200` amounts |
| B1 | fees ↔ rate card | a SALE row's `mdr_rate_bps` ≠ rate-card bps, or \|mdr − contract MDR\| > fee tol | BATCH | FEE_OR_TAX_VARIANCE / `mdr_rate_change_unannounced` | Σ over the batch's SALE rows of (mdr + gst) − (contract MDR + its statutory GST) |
| B2 | GST ↔ statute | a SALE row's MDR is right (bps and amount), and 0 < \|gst − statutory GST(mdr)\| ≤ GST band | TXN | FEE_OR_TAX_VARIANCE / `gst_rounding` | gst − statutory GST (row ccy) |
| B3 | gateway arithmetic | net ≠ gross − mdr − gst; or a SALE with the MDR right but the GST off by more than the band; or a REFUND with non-zero `mdr_rate_bps`, mdr or gst | TXN | UNEXPLAINED_BREAK / `unexplained_amount_delta` | net − expected net (SALE: gross − contract MDR − its statutory GST; REFUND: gross) |
| C1 | batch ↔ bank | a batch has no bank line | BATCH | MISSING_LEG / `missing_bank_leg` | −Σnet (batch ccy) |
| C2 | 〃 | it has *n* ≥ 2 | BATCH | DUPLICATE_POSTING / `duplicate_bank_line` | Σ line amounts − the amount of the lowest `bank_ref` (INR) |
| C3 | 〃 | one line, and \|delta_days\| > date tol | BATCH | TIMING_DIFFERENCE / same month: `settlement_lag_T+2`; different month: `settlement_lag_cross_month` | `delta_days` (see 4.3) |
| C4 | 〃 | one line, foreign batch, \|amount − orig × mid(value date)\| × 10⁴ > fx tol × orig × mid(value date) | BATCH | FX_VARIANCE / `fx_spread_beyond_tolerance` | amount − round_half_even(orig × mid(value date), 2) (INR) |
| C5 | 〃 | one line, and \|received − Σnet\| > amount tol, where received = `orig_amount` (foreign) or `amount` (INR) | BATCH | attributed (check E): AMOUNT_MISMATCH / `partial_refund_netted`; otherwise UNEXPLAINED_BREAK / `unexplained_amount_delta` | received − Σnet (batch ccy) |
| C6 | 〃 | a bank line's `settlement_ref` is no batch (orphan) | BATCH | UNEXPLAINED_BREAK / `unexplained_amount_delta` | Σ line amounts (INR) |
| D1 | batch ↔ GL settlement journal | a batch has no `SETTLEMENT` journal | BATCH | MISSING_LEG / `missing_gl_leg` | −Σnet (batch ccy) |
| D2 | 〃 | it has *n* ≥ 2 | BATCH | DUPLICATE_POSTING / `duplicate_gl_posting` | Σ bank-line amounts − that of the lowest `journal_id` (INR) |
| D3 | 〃 | one journal, foreign batch, its `5100` line's `fx_snapshot_id` ≠ the snapshot valid at the posting date | BATCH | FX_VARIANCE / `fx_snapshot_mismatch` | Σ functional of `5100`+`1300` − Σ round_half_even(amount × mid(posting date), 2) (INR); `fx_snapshot_id` = the id used |
| D4 | 〃 | one journal, and anything else differs from the expected journal (list below) | BATCH | UNEXPLAINED_BREAK / `unexplained_amount_delta` | null |
| D5 | 〃 | a `SETTLEMENT` journal's reference is no batch (orphan) | BATCH | UNEXPLAINED_BREAK / `unexplained_amount_delta` | Σ bank-line amounts (INR) |
| E1 | unbatched refunds | an unbatched REFUND is not attributed (check E) | TXN | UNEXPLAINED_BREAK / `unexplained_amount_delta` | gross (row ccy) |

**D4: the expected settlement journal** of batch *b* with one journal *s*:
- If the batch has one bank line, *s* posts on its value date, and its bank line's amount
  equals that line's amount (within amount tol).
- *s*'s bank line uses the `gl_account_code` of the merchant's bank (`merchants.csv` →
  `bank_accounts.csv`).
- `5100` = Σmdr, `1300` = Σgst and `1200` = −Σgross (amounts, within amount tol).
  `1200` functional = −Σ F(t).
- `5100` and `1300` carry the same `fx_rate` and `fx_snapshot_id`. Each line's functional
  amount = round_half_even(amount × `fx_rate`, 2). For INR: rate `1.000000`, no snapshot.
  For foreign: `fx_rate` = the `mid_rate` of the snapshot named by `fx_snapshot_id`.
- A snapshot id that differs from the one valid at the posting date is D3, not D4.

**Check E: attribution of unbatched refunds.** For each C5 finding, look for unbatched
REFUND rows *u* with the batch's merchant and currency and `gross(u)` = the C5 delta,
exactly. The finding is *attributed* to *u* when there is exactly one such *u*, and *u*
matches no other C5 finding. An attributed refund belongs to its batch's break; every other
unbatched refund is an E1 finding.

### 4. Classification

#### 4.1 One break per key

Group findings by `break_key`. The break's **category and sub-type are those of the
winning finding**. The winner has the earliest category in C-2 order (DUPLICATE_POSTING,
MISSING_LEG, TIMING_DIFFERENCE, FX_VARIANCE, FEE_OR_TAX_VARIANCE, AMOUNT_MISMATCH,
UNEXPLAINED_BREAK); ties go to the earlier check in table order A1 … E1. The delta fields
come from the winning finding.

Example: a missing bank leg yields C1 and D1, both MISSING_LEG. C1 is earlier, so the
break is `missing_bank_leg`.

#### 4.2 Records of a break: the key's whole footprint

| Key | `gateway_txn_ids` | `bank_line_refs` | `gl_line_refs` (`journal_id:line_no`) |
|---|---|---|---|
| `TXN:t` | `[t]` if *t* is a gateway row, else `[]` | `[]` | every line of every `GATEWAY_TXN` journal whose reference is *t* |
| `BATCH:b` | every gateway row of *b*, plus a refund attributed to *b* | every bank line whose `settlement_ref` is *b* | every line of every `SETTLEMENT` journal whose reference is *b* |

Each list is sorted ascending. These refs describe the key, not the cause, so two
implementations cannot disagree about which records were "involved".

#### 4.3 Other fields

- `batch_id`: *b* for `BATCH:b`; the row's `settlement_batch_id` for `TXN:t` (null if none).
- `valid_date`: for `TXN`, the row's business date (orphan: the journal's posting date).
  For `BATCH`, the batch's expected settlement date (orphan: the earliest value or posting
  date). C-8 converts a break's delta at the snapshot valid on this date.
- `delta_amount`, `delta_currency`: exact decimals (2 dp) and the currency stated in the
  table, or both null.
- `delta_days`: C3 only. It is the signed count of business days from the expected date
  *E* to the value date *V*: the number of business days *d* with min(*E*,*V*) < *d* ≤
  max(*E*,*V*), negative when *V* < *E*.
- `fx_snapshot_id`: D3 only.

#### 4.4 Tolerances (`run/tolerances.config.yaml`)

All four ledger currencies have 2 minor units, so one minor unit is 0.01.

| Key | Default | Applies to | Rule |
|---|---|---|---|
| `amount_tolerance_minor_units` | 0 | A3, C5, D4 | a difference counts when \|a − b\| > tol × 0.01 |
| `fee_tolerance_minor_units` | 0 | B1, B2, B3 | the MDR is "right" when the bps match and \|mdr − contract MDR\| ≤ tol × 0.01 |
| `gst_rounding_band_minor_units` | 1 | B2, B3 | 0 < \|Δgst\| ≤ band × 0.01 is B2; more is B3 |
| `fx_tolerance_bps` | 25 | C4 | clean when \|amount − orig × mid\| × 10⁴ ≤ tol × orig × mid, exact (no rounding). Exactly 25 bps is clean. |
| `settlement_date_tolerance_bd` | 0 | C3 | a timing finding when \|delta_days\| > tol |

### 5. The 12 sub-types (the injection contract)

Each sub-type maps to exactly one category. The table also fixes what the generator
injects, so that exactly one break with exactly these fields appears.

| Sub-type | Category | Key | Found by | Injection (generator) | Eligible targets | delta |
|---|---|---|---|---|---|---|
| settlement_lag_T+2 | TIMING_DIFFERENCE | BATCH | C3 (same month) | bank value date = expected + 2 bd; the bank line, FX conversion and GL settlement all use that date | expected + 2 bd is in the expected date's month and in the statement window | `delta_days` = +2 |
| settlement_lag_cross_month | TIMING_DIFFERENCE | BATCH | C3 (other month) | value date = expected + *k* bd, *k* ∈ 1..3, in a later month; as above | some *k* ∈ 1..3 crosses the month, inside the window | `delta_days` = +*k* |
| mdr_rate_change_unannounced | FEE_OR_TAX_VARIANCE | BATCH | B1 | every SALE row charged contract bps + Δ, Δ ∈ 15..60 bps, not in the rate card; MDR, GST and net recomputed, and the bank and GL follow the rows | INR batch | Σ(mdr + gst) − Σ(contract MDR + its GST), INR |
| gst_rounding | FEE_OR_TAX_VARIANCE | TXN | B2 | gst = statutory GST ± 0.01, net adjusted; the bank and GL follow | SALE row with statutory GST ≥ 0.01 | ±0.01, row currency |
| fx_spread_beyond_tolerance | FX_VARIANCE | BATCH | C4 | bank rate = mid(value date) × (1 − *s*), *s* ∈ 75..300 bps | foreign batch | bank INR − round(orig × mid, 2), INR |
| fx_snapshot_mismatch | FX_VARIANCE | BATCH | D3 | the GL settlement's `5100`/`1300` lines use the snapshot valid at value date − *k* bd, *k* ∈ 1..5 (rate, id and functional amounts); the residual absorbs the difference | foreign batch | Σ functional − Σ at the right mid, INR; `fx_snapshot_id` = id used |
| duplicate_gl_posting | DUPLICATE_POSTING | TXN | A2 | a second identical `GATEWAY_TXN` journal, same posting date, later `journal_id` | SALE row | +gross, row currency |
| duplicate_bank_line | DUPLICATE_POSTING | BATCH | C2 | a second bank line: same amount, value date and batch, new `bank_ref` | any batch | +line amount, INR |
| missing_gl_leg | MISSING_LEG | TXN | A1 | the row's `GATEWAY_TXN` journal is not posted | SALE row | −gross, row currency |
| missing_bank_leg | MISSING_LEG | BATCH | C1 (and D1) | neither the bank line nor the GL settlement journal exists | any batch | −Σnet, batch currency |
| partial_refund_netted | AMOUNT_MISMATCH | BATCH | C5 + E | a new unbatched REFUND row *u* returns 10–90 % of an earlier, unrefunded SALE of the batch's merchant; its `GATEWAY_TXN` journal is posted; the bank credits Σnet − *r*; the GL settlement books that credit (residual *r* to `1999`) | INR batch; *r* unique among the merchant's unbatched refunds | −*r*, INR |
| unexplained_amount_delta | UNEXPLAINED_BREAK | TXN | A3 | the row's `GATEWAY_TXN` journal books gross + δ on both lines (functional at the same rate); δ = ±1.00..5000.00, \|δ\| ∉ {mdr, gst, mdr + gst}, gross + δ > 0 | SALE row | +δ, row currency |

**Generator obligations.** "Exactly the manifest" holds only if every injection meets
these:

- **G1 (A2).** Each gateway row, bank line and GL journal is touched by at most one break.
  A batch hosts at most one batch-level break, and none together with a txn-level one.
  `touched_refs` are pairwise disjoint, else `InjectionOverlapError`. The sale refunded by
  a `partial_refund_netted` row counts as touched.
- **G2.** Derived records follow the injected ones: batch totals, bank credits (amount and
  FX), statements and running balances, GL settlement journals and residuals are computed
  *after* row-level edits. No check other than the "Found by" one fires for the key, and no
  finding appears under any other key.
- **G3.** Txn-level targets are SALE rows of batches with no batch-level break. Lags keep
  value dates on business days inside the statement window.
- **G4.** Sub-type names describe the injected pattern: `settlement_lag_T+2` always lags by
  2 bd, even though C3 classifies any same-month lag that way.

### 6. Reference SQL (DuckDB 2.0.1)

The rules above, as one executable script, run from the dataset root. It is the
normative statement of every rule (A4), and the L03 matcher starts from it. The L00 oracle
is an independent plain-Python implementation of the same rules. Two DuckDB traps the
script avoids, because either one would break I-1:

- `round(DECIMAL, n)` rounds half away from zero. The script uses `round_even`, checked
  against Python `Decimal` `ROUND_HALF_EVEN` on 20,000 values, all ties included.
- `DECIMAL / DECIMAL` returns `DOUBLE`. The script never divides: basis points are
  multiplied by `0.0001`.

Contract violations (section 2) are not re-checked here.

```sql
-- 6.1 Settings: tolerances from run/tolerances.config.yaml; GST is statutory (section 3).
SET VARIABLE fx_tolerance_bps = 25;
SET VARIABLE amount_tolerance_minor_units = 0;
SET VARIABLE settlement_date_tolerance_bd = 0;
SET VARIABLE gst_rounding_band_minor_units = 1;
SET VARIABLE fee_tolerance_minor_units = 0;
SET VARIABLE gst_bps = 1800;
SET VARIABLE minor_unit = 0.01;  -- INR, USD, EUR and AED all have 2 minor units

CREATE MACRO money(x) AS round_even(x, 2);  -- half-even at 2 dp, exact on DECIMAL
CREATE MACRO bps(n) AS n * 0.0001;           -- exact; never divide DECIMALs
CREATE MACRO statutory_gst(mdr) AS money(mdr * bps(getvariable('gst_bps')));
CREATE MACRO amount_tol() AS getvariable('amount_tolerance_minor_units') * getvariable('minor_unit');
CREATE MACRO fee_tol() AS getvariable('fee_tolerance_minor_units') * getvariable('minor_unit');
CREATE MACRO gst_band() AS getvariable('gst_rounding_band_minor_units') * getvariable('minor_unit');
```

```sql
-- 6.2 Staging: the contract's files as typed tables (money DECIMAL(38,10)).
CREATE TABLE gateway AS
SELECT gateway_txn_id AS txn_id, merchant_id, txn_type, original_txn_id, payment_method,
       business_date::DATE AS business_date, currency,
       gross_amount::DECIMAL(38,10) AS gross, mdr_rate_bps::INTEGER AS mdr_bps,
       mdr_fee::DECIMAL(38,10) AS mdr, gst_on_mdr::DECIMAL(38,10) AS gst,
       net_amount::DECIMAL(38,10) AS net, settlement_batch_id AS batch_id,
       expected_settlement_date::DATE AS expected_date
FROM read_csv('ledgers/gateway/gateway_txns_*.csv', header = true, all_varchar = true);

CREATE TABLE rate_cards AS
SELECT merchant_id, payment_method, effective_from::DATE AS effective_from, mdr_bps::INTEGER AS mdr_bps
FROM read_csv('reference/rate_cards.csv', header = true, all_varchar = true);

CREATE TABLE fx_snapshots AS
SELECT snapshot_id, currency, valid_date::DATE AS valid_date, mid_rate::DECIMAL(38,10) AS mid_rate
FROM read_csv('reference/fx_snapshots.csv', header = true, all_varchar = true);

CREATE TABLE business_calendar AS
SELECT "date"::DATE AS day, is_business_day = 'true' AS is_business_day
FROM read_csv('reference/business_calendar.csv', header = true, all_varchar = true);

CREATE TABLE bank_gl_account AS  -- merchant -> GL code of its bank's settlement account
SELECT m.merchant_id, a.gl_account_code
FROM read_csv('reference/merchants.csv', header = true, all_varchar = true) m
JOIN read_csv('reference/bank_accounts.csv', header = true, all_varchar = true) a USING (bank);

CREATE TABLE mt940_tag AS  -- every MT940 line with its position in the file
SELECT filename, unnest(tags) AS tag, unnest(range(1, len(tags) + 1)) AS n
FROM (SELECT filename, string_split(content, chr(13) || chr(10)) AS tags
      FROM read_text('ledgers/bank/bank_a_*.mt940'));

CREATE TABLE bank_line AS
SELECT regexp_extract(t.tag, '//(BRA[0-9]{11})$', 1) AS bank_ref,
       strptime(substr(t.tag, 5, 6), '%y%m%d')::DATE AS value_date,
       replace(regexp_extract(t.tag, 'C([0-9]+,[0-9]{2})NTRF', 1), ',', '.')::DECIMAL(38,10) AS amount,
       regexp_extract(t.tag, 'NTRF(SB[0-9]{8})//', 1) AS settlement_ref,
       nullif(regexp_extract(i.tag, '/ORIG/([A-Z]{3}) ', 1), '') AS orig_currency,
       nullif(regexp_extract(i.tag, '/ORIG/[A-Z]{3} ([0-9]+\.[0-9]{2})/', 1), '')::DECIMAL(38,10) AS orig_amount
FROM mt940_tag t JOIN mt940_tag i ON i.filename = t.filename AND i.n = t.n + 1  -- :61: then its :86:
WHERE t.tag LIKE ':61:%'
UNION ALL
SELECT bank_ref, value_date::DATE, amount::DECIMAL(38,10), settlement_ref,
       orig_currency, orig_amount::DECIMAL(38,10)
FROM read_csv('ledgers/bank/bank_b_*.csv', header = true, all_varchar = true);

CREATE TABLE gl AS
SELECT journal_id, line_no::INTEGER AS line_no, journal_type, posting_date::DATE AS posting_date,
       account_code, currency, amount::DECIMAL(38,10) AS amount,
       functional_amount::DECIMAL(38,10) AS functional, fx_rate::DECIMAL(38,10) AS fx_rate,
       fx_snapshot_id, reference
FROM read_csv('ledgers/erp/gl_journal_lines_*.csv', header = true, all_varchar = true);
```

```sql
-- 6.3 Derived tables.
CREATE TABLE txn AS  -- gateway rows + contracted bps + the mid valid at the business date
SELECT g.*, r.mdr_bps AS contract_bps, f.snapshot_id AS txn_snapshot_id,
       CASE WHEN g.currency = 'INR' THEN 1 ELSE f.mid_rate END::DECIMAL(38,10) AS txn_mid,
       money(g.gross * r.mdr_bps * 0.0001) AS contract_mdr
FROM gateway g
ASOF LEFT JOIN rate_cards r
  ON g.merchant_id = r.merchant_id AND g.payment_method = r.payment_method
 AND g.business_date >= r.effective_from
ASOF LEFT JOIN fx_snapshots f ON g.currency = f.currency AND g.business_date >= f.valid_date;

CREATE TABLE batch AS
SELECT batch_id, any_value(merchant_id) AS merchant_id, any_value(currency) AS currency,
       any_value(expected_date) AS expected_date, sum(gross) AS gross, sum(mdr) AS mdr,
       sum(gst) AS gst, sum(net) AS net, sum(money(gross * txn_mid)) AS functional
FROM txn WHERE batch_id IS NOT NULL GROUP BY batch_id;

CREATE TABLE unbatched AS SELECT * FROM txn WHERE batch_id IS NULL;

CREATE TABLE txn_journal AS
SELECT journal_id, reference, any_value(posting_date) AS posting_date,
       any_value(currency) AS currency,
       any_value(amount) FILTER (WHERE account_code = '1200') AS amount,
       any_value(functional) FILTER (WHERE account_code = '1200') AS functional,
       any_value(fx_rate) FILTER (WHERE account_code = '1200') AS fx_rate,
       any_value(fx_snapshot_id) FILTER (WHERE account_code = '1200') AS fx_snapshot_id
FROM gl WHERE journal_type = 'GATEWAY_TXN' GROUP BY journal_id, reference;

CREATE TABLE settlement_journal AS
SELECT journal_id, reference AS batch_id, any_value(posting_date) AS posting_date,
       any_value(account_code) FILTER (WHERE line_no = 1) AS bank_account,
       any_value(amount) FILTER (WHERE line_no = 1) AS bank_amount,
       any_value(amount) FILTER (WHERE account_code = '5100') AS mdr,
       any_value(functional) FILTER (WHERE account_code = '5100') AS mdr_functional,
       any_value(fx_rate) FILTER (WHERE account_code = '5100') AS mdr_rate,
       any_value(fx_snapshot_id) FILTER (WHERE account_code = '5100') AS mdr_snapshot,
       any_value(amount) FILTER (WHERE account_code = '1300') AS gst,
       any_value(functional) FILTER (WHERE account_code = '1300') AS gst_functional,
       any_value(fx_rate) FILTER (WHERE account_code = '1300') AS gst_rate,
       any_value(fx_snapshot_id) FILTER (WHERE account_code = '1300') AS gst_snapshot,
       any_value(amount) FILTER (WHERE line_no = 4) AS clearing,
       any_value(functional) FILTER (WHERE line_no = 4) AS clearing_functional
FROM gl WHERE journal_type = 'SETTLEMENT' GROUP BY journal_id, reference;

CREATE TABLE one_bank_line AS  -- batches with exactly one bank line, + mid at its value date
SELECT l.*, f.mid_rate AS value_mid
FROM (SELECT * FROM bank_line QUALIFY count(*) OVER (PARTITION BY settlement_ref) = 1) l
ASOF LEFT JOIN fx_snapshots f ON l.orig_currency = f.currency AND l.value_date >= f.valid_date;

CREATE TABLE one_journal AS
SELECT * FROM settlement_journal QUALIFY count(*) OVER (PARTITION BY batch_id) = 1;

CREATE TABLE findings (
  finding VARCHAR, check_order INTEGER, break_key VARCHAR, key_kind VARCHAR,
  category VARCHAR, subtype VARCHAR, batch_id VARCHAR, valid_date DATE,
  delta_amount DECIMAL(38,10), delta_currency VARCHAR, delta_days INTEGER,
  fx_snapshot_id VARCHAR);
```

```sql
-- 6.4 A: gateway row <-> GATEWAY_TXN journals (reference = gateway_txn_id).
INSERT INTO findings  -- A1 missing
SELECT 'A1', 1, 'TXN:' || t.txn_id, 'TXN', 'MISSING_LEG', 'missing_gl_leg', t.batch_id,
       t.business_date, -t.gross, t.currency, NULL, NULL
FROM txn t WHERE t.txn_id NOT IN (SELECT reference FROM txn_journal);

INSERT INTO findings  -- A2 duplicate
SELECT 'A2', 2, 'TXN:' || t.txn_id, 'TXN', 'DUPLICATE_POSTING', 'duplicate_gl_posting',
       t.batch_id, t.business_date, (j.n - 1) * t.gross, t.currency, NULL, NULL
FROM txn t JOIN (SELECT reference, count(*) AS n FROM txn_journal GROUP BY reference HAVING n > 1) j
  ON j.reference = t.txn_id;

INSERT INTO findings  -- A3 amount, A4 anything else about the one journal
SELECT CASE WHEN abs(j.amount - t.gross) > amount_tol() THEN 'A3' ELSE 'A4' END,
       CASE WHEN abs(j.amount - t.gross) > amount_tol() THEN 3 ELSE 4 END,
       'TXN:' || t.txn_id, 'TXN', 'UNEXPLAINED_BREAK', 'unexplained_amount_delta', t.batch_id,
       t.business_date,
       CASE WHEN abs(j.amount - t.gross) > amount_tol() THEN j.amount - t.gross END,
       CASE WHEN abs(j.amount - t.gross) > amount_tol() THEN t.currency END, NULL, NULL
FROM txn t
JOIN (SELECT * FROM txn_journal QUALIFY count(*) OVER (PARTITION BY reference) = 1) j
  ON j.reference = t.txn_id
WHERE abs(j.amount - t.gross) > amount_tol()
   OR j.posting_date <> t.business_date
   OR j.currency <> t.currency
   OR j.fx_rate <> t.txn_mid
   OR j.fx_snapshot_id IS DISTINCT FROM (CASE WHEN t.currency = 'INR' THEN NULL ELSE t.txn_snapshot_id END)
   OR j.functional <> money(t.gross * t.txn_mid);

INSERT INTO findings  -- A5 orphan txn journal
SELECT 'A5', 5, 'TXN:' || j.reference, 'TXN', 'UNEXPLAINED_BREAK', 'unexplained_amount_delta',
       NULL, min(j.posting_date), sum(j.amount), any_value(j.currency), NULL, NULL
FROM txn_journal j WHERE j.reference NOT IN (SELECT txn_id FROM txn) GROUP BY j.reference;
```

```sql
-- 6.5 B: gateway fees <-> rate card and statutory GST.
INSERT INTO findings  -- B1 MDR off contract, one finding per batch
SELECT 'B1', 6, 'BATCH:' || t.batch_id, 'BATCH', 'FEE_OR_TAX_VARIANCE',
       'mdr_rate_change_unannounced', t.batch_id, any_value(t.expected_date),
       sum(t.mdr + t.gst - t.contract_mdr - statutory_gst(t.contract_mdr)),
       any_value(t.currency), NULL, NULL
FROM txn t WHERE t.txn_type = 'SALE' AND t.batch_id IS NOT NULL
GROUP BY t.batch_id
HAVING bool_or(t.mdr_bps <> t.contract_bps OR abs(t.mdr - t.contract_mdr) > fee_tol());

INSERT INTO findings  -- B2 GST rounding (MDR right, GST within the band)
SELECT 'B2', 7, 'TXN:' || t.txn_id, 'TXN', 'FEE_OR_TAX_VARIANCE', 'gst_rounding', t.batch_id,
       t.business_date, t.gst - statutory_gst(t.mdr), t.currency, NULL, NULL
FROM txn t
WHERE t.txn_type = 'SALE' AND t.mdr_bps = t.contract_bps AND abs(t.mdr - t.contract_mdr) <= fee_tol()
  AND t.gst <> statutory_gst(t.mdr) AND abs(t.gst - statutory_gst(t.mdr)) <= gst_band();

INSERT INTO findings  -- B3 gateway arithmetic
SELECT 'B3', 8, 'TXN:' || t.txn_id, 'TXN', 'UNEXPLAINED_BREAK', 'unexplained_amount_delta',
       t.batch_id, t.business_date,
       t.net - CASE WHEN t.txn_type = 'SALE'
                    THEN t.gross - t.contract_mdr - statutory_gst(t.contract_mdr)
                    ELSE t.gross END,
       t.currency, NULL, NULL
FROM txn t
WHERE t.net <> t.gross - t.mdr - t.gst
   OR (t.txn_type = 'SALE' AND t.mdr_bps = t.contract_bps AND abs(t.mdr - t.contract_mdr) <= fee_tol()
       AND abs(t.gst - statutory_gst(t.mdr)) > gst_band())
   OR (t.txn_type = 'REFUND' AND (t.mdr_bps <> 0 OR t.mdr <> 0 OR t.gst <> 0));
```

```sql
-- 6.6 C: batch <-> bank lines (settlement_ref = batch_id), and E: refund attribution.
INSERT INTO findings  -- C1 missing
SELECT 'C1', 9, 'BATCH:' || b.batch_id, 'BATCH', 'MISSING_LEG', 'missing_bank_leg', b.batch_id,
       b.expected_date, -b.net, b.currency, NULL, NULL
FROM batch b WHERE b.batch_id NOT IN (SELECT settlement_ref FROM bank_line);

INSERT INTO findings  -- C2 duplicate
SELECT 'C2', 10, 'BATCH:' || b.batch_id, 'BATCH', 'DUPLICATE_POSTING', 'duplicate_bank_line',
       b.batch_id, any_value(b.expected_date), sum(l.amount) - arg_min(l.amount, l.bank_ref),
       'INR', NULL, NULL
FROM batch b JOIN bank_line l ON l.settlement_ref = b.batch_id
GROUP BY b.batch_id HAVING count(*) > 1;

INSERT INTO findings  -- C3 timing
SELECT 'C3', 11, 'BATCH:' || b.batch_id, 'BATCH', 'TIMING_DIFFERENCE',
       CASE WHEN date_trunc('month', l.value_date) = date_trunc('month', b.expected_date)
            THEN 'settlement_lag_T+2' ELSE 'settlement_lag_cross_month' END,
       b.batch_id, b.expected_date, NULL, NULL, d.delta_days, NULL
FROM batch b JOIN one_bank_line l ON l.settlement_ref = b.batch_id,
LATERAL (SELECT (sign(l.value_date - b.expected_date) * count(*))::INTEGER AS delta_days
         FROM business_calendar c
         WHERE c.is_business_day AND c.day > least(l.value_date, b.expected_date)
           AND c.day <= greatest(l.value_date, b.expected_date)) d
WHERE abs(d.delta_days) > getvariable('settlement_date_tolerance_bd');

INSERT INTO findings  -- C4 FX spread beyond tolerance
SELECT 'C4', 12, 'BATCH:' || b.batch_id, 'BATCH', 'FX_VARIANCE', 'fx_spread_beyond_tolerance',
       b.batch_id, b.expected_date, l.amount - money(l.orig_amount * l.value_mid), 'INR', NULL, NULL
FROM batch b JOIN one_bank_line l ON l.settlement_ref = b.batch_id
WHERE b.currency <> 'INR'
  AND abs(l.amount - l.orig_amount * l.value_mid) * 10000
      > getvariable('fx_tolerance_bps') * l.orig_amount * l.value_mid;

CREATE TABLE amount_delta AS  -- C5 candidates: received (batch currency) - batch net
SELECT b.batch_id, b.merchant_id, b.currency, b.expected_date,
       coalesce(l.orig_amount, l.amount) - b.net AS delta
FROM batch b JOIN one_bank_line l ON l.settlement_ref = b.batch_id
WHERE abs(coalesce(l.orig_amount, l.amount) - b.net) > amount_tol();

CREATE TABLE attribution AS  -- E: a unique refund <-> a unique C5 delta
SELECT d.batch_id, u.txn_id AS refund_id
FROM amount_delta d JOIN unbatched u
  ON u.txn_type = 'REFUND' AND u.merchant_id = d.merchant_id AND u.currency = d.currency
 AND u.gross = d.delta
QUALIFY count(*) OVER (PARTITION BY d.batch_id) = 1 AND count(*) OVER (PARTITION BY u.txn_id) = 1;

INSERT INTO findings  -- C5 amount: attributed or unexplained
SELECT 'C5', 13, 'BATCH:' || d.batch_id, 'BATCH',
       CASE WHEN a.refund_id IS NULL THEN 'UNEXPLAINED_BREAK' ELSE 'AMOUNT_MISMATCH' END,
       CASE WHEN a.refund_id IS NULL THEN 'unexplained_amount_delta' ELSE 'partial_refund_netted' END,
       d.batch_id, d.expected_date, d.delta, d.currency, NULL, NULL
FROM amount_delta d LEFT JOIN attribution a USING (batch_id);

INSERT INTO findings  -- C6 orphan bank lines
SELECT 'C6', 14, 'BATCH:' || l.settlement_ref, 'BATCH', 'UNEXPLAINED_BREAK',
       'unexplained_amount_delta', NULL, min(l.value_date), sum(l.amount), 'INR', NULL, NULL
FROM bank_line l WHERE l.settlement_ref NOT IN (SELECT batch_id FROM batch)
GROUP BY l.settlement_ref;
```

```sql
-- 6.7 D: batch <-> SETTLEMENT journals (reference = batch_id).
INSERT INTO findings  -- D1 missing
SELECT 'D1', 15, 'BATCH:' || b.batch_id, 'BATCH', 'MISSING_LEG', 'missing_gl_leg', b.batch_id,
       b.expected_date, -b.net, b.currency, NULL, NULL
FROM batch b WHERE b.batch_id NOT IN (SELECT batch_id FROM settlement_journal);

INSERT INTO findings  -- D2 duplicate
SELECT 'D2', 16, 'BATCH:' || b.batch_id, 'BATCH', 'DUPLICATE_POSTING', 'duplicate_gl_posting',
       b.batch_id, any_value(b.expected_date),
       sum(s.bank_amount) - arg_min(s.bank_amount, s.journal_id), 'INR', NULL, NULL
FROM batch b JOIN settlement_journal s USING (batch_id)
GROUP BY b.batch_id HAVING count(*) > 1;

INSERT INTO findings  -- D3 FX snapshot mismatch
SELECT 'D3', 17, 'BATCH:' || b.batch_id, 'BATCH', 'FX_VARIANCE', 'fx_snapshot_mismatch',
       b.batch_id, b.expected_date,
       s.mdr_functional + s.gst_functional - money(s.mdr * f.mid_rate) - money(s.gst * f.mid_rate),
       'INR', NULL, s.mdr_snapshot
FROM batch b JOIN one_journal s USING (batch_id)
ASOF JOIN fx_snapshots f ON f.currency = b.currency AND s.posting_date >= f.valid_date
WHERE b.currency <> 'INR' AND s.mdr_snapshot IS DISTINCT FROM f.snapshot_id;

INSERT INTO findings  -- D4 anything else differs from the expected settlement journal
SELECT 'D4', 18, 'BATCH:' || b.batch_id, 'BATCH', 'UNEXPLAINED_BREAK',
       'unexplained_amount_delta', b.batch_id, b.expected_date, NULL, NULL, NULL, NULL
FROM batch b
JOIN one_journal s USING (batch_id)
JOIN bank_gl_account g ON g.merchant_id = b.merchant_id
LEFT JOIN one_bank_line l ON l.settlement_ref = b.batch_id
LEFT JOIN fx_snapshots f ON f.snapshot_id = s.mdr_snapshot
WHERE s.posting_date <> l.value_date
   OR abs(s.bank_amount - l.amount) > amount_tol()
   OR s.bank_account <> g.gl_account_code
   OR abs(s.mdr - b.mdr) > amount_tol() OR abs(s.gst - b.gst) > amount_tol()
   OR abs(s.clearing + b.gross) > amount_tol()
   OR s.clearing_functional <> -b.functional
   OR s.gst_rate <> s.mdr_rate OR s.gst_snapshot IS DISTINCT FROM s.mdr_snapshot
   OR s.mdr_functional <> money(s.mdr * s.mdr_rate)
   OR s.gst_functional <> money(s.gst * s.gst_rate)
   OR (b.currency = 'INR' AND (s.mdr_rate <> 1 OR s.mdr_snapshot IS NOT NULL))
   OR (b.currency <> 'INR' AND s.mdr_rate IS DISTINCT FROM f.mid_rate);

INSERT INTO findings  -- D5 orphan settlement journals
SELECT 'D5', 19, 'BATCH:' || s.batch_id, 'BATCH', 'UNEXPLAINED_BREAK',
       'unexplained_amount_delta', NULL, min(s.posting_date), sum(s.bank_amount), 'INR', NULL, NULL
FROM settlement_journal s WHERE s.batch_id NOT IN (SELECT batch_id FROM batch)
GROUP BY s.batch_id;

-- 6.8 E1: unbatched refunds that no C5 delta explains.
INSERT INTO findings
SELECT 'E1', 20, 'TXN:' || u.txn_id, 'TXN', 'UNEXPLAINED_BREAK', 'unexplained_amount_delta',
       NULL, u.business_date, u.gross, u.currency, NULL, NULL
FROM unbatched u WHERE u.txn_id NOT IN (SELECT refund_id FROM attribution);
```

```sql
-- 6.9 Breaks: one per key; C-2 precedence, then check order; refs = the key's footprint.
CREATE TABLE breaks AS
WITH winner AS (
  SELECT * FROM findings
  QUALIFY row_number() OVER (
    PARTITION BY break_key
    ORDER BY list_position(['DUPLICATE_POSTING', 'MISSING_LEG', 'TIMING_DIFFERENCE',
                            'FX_VARIANCE', 'FEE_OR_TAX_VARIANCE', 'AMOUNT_MISMATCH',
                            'UNEXPLAINED_BREAK'], category),
             check_order) = 1)
SELECT w.break_key, w.key_kind, w.category, w.subtype, w.batch_id, w.valid_date,
       coalesce((SELECT list(t.txn_id ORDER BY t.txn_id) FROM txn t
                 WHERE (w.key_kind = 'TXN' AND 'TXN:' || t.txn_id = w.break_key)
                    OR (w.key_kind = 'BATCH' AND ('BATCH:' || t.batch_id = w.break_key
                        OR t.txn_id IN (SELECT refund_id FROM attribution a
                                        WHERE 'BATCH:' || a.batch_id = w.break_key)))),
                []) AS gateway_txn_ids,
       coalesce((SELECT list(l.bank_ref ORDER BY l.bank_ref) FROM bank_line l
                 WHERE w.key_kind = 'BATCH' AND 'BATCH:' || l.settlement_ref = w.break_key),
                []) AS bank_line_refs,
       coalesce((SELECT list(x.ref ORDER BY x.ref)
                 FROM (SELECT journal_id || ':' || line_no AS ref, journal_type, reference FROM gl) x
                 WHERE (w.key_kind = 'TXN' AND x.journal_type = 'GATEWAY_TXN'
                        AND 'TXN:' || x.reference = w.break_key)
                    OR (w.key_kind = 'BATCH' AND x.journal_type = 'SETTLEMENT'
                        AND 'BATCH:' || x.reference = w.break_key)),
                []) AS gl_line_refs,
       w.delta_amount, w.delta_currency, w.delta_days, w.fx_snapshot_id
FROM winner w;

SELECT * FROM breaks ORDER BY break_key;
```

`journal_id:line_no` refs sort correctly as text because journal ids are fixed-width and a
journal has fewer than 10 lines.

## Options considered

1. **Classify per discrepancy, not per key.** One break per mismatching record pair.
   Rejected: a missing bank leg would be two breaks (bank and GL), and one injected event
   would no longer be one labelled break (A3).
2. **Leave unmatched patterns unclassified.** Rejected: "0 extra" would then prove nothing
   about discrepancies outside the 12 patterns. A planted, unlabelled break (A10) has to
   surface as *some* break.
3. **Refs = only the records that "caused" the finding.** Rejected: "caused" invites
   disagreement (is the bank line of a lagged batch involved, or only its date?). The key's
   footprint is unambiguous.
4. **Total rules with fallbacks into UNEXPLAINED_BREAK, keyed footprints, C-2 winner.**
   Chosen.

## Consequences

- The oracle, the generator and the L03 matcher share one definition. Changing a rule
  changes this ADR, the oracle and the generator together. The golden set records the ADR
  version through its source run.
- `unexplained_amount_delta`, `missing_gl_leg` and `duplicate_gl_posting` double as the
  fallback sub-types of their categories (A3–A5, B3, C5, C6, D1, D2, D4, D5, E1). The
  generator injects them only in the form of section 5. `SUBTYPE_KEY_KIND` in
  `ledgerproof.core.taxonomy` therefore states the *injected* key kind; a fallback can
  carry the other one.
- `fx_tolerance_bps` is checked exactly, without rounding, so "exactly 25 bps" is clean
  by definition.
- The statutory GST rate is part of this ADR, not of the tolerances config. If the tax law
  changes, this ADR gets a new version.
- The SQL was executed with DuckDB 2.0.1. On clean generated datasets (seed 42; 20,000
  and 100,000 rows) it finds nothing. Hand-perturbed copies of the 20,000-row dataset were
  also run: each of the 12 injections of section 5 alone, a planted bank amount change
  (C5 + D4, A10), and an unattributed unbatched refund (E1). The same 14 cases were also
  applied all together, on disjoint targets. Every run gave exactly the expected breaks, with
  their key, category, sub-type, delta, dates and refs, and nothing else. DuckDB is not a
  project dependency in L00; L03 adopts the script with its own pinned version.
