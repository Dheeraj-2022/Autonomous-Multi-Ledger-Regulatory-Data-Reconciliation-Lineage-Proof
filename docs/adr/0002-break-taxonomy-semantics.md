# ADR-0002: Break semantics: checks, classification and the 12 sub-types

- **Status:** Accepted (L00, 2026-12-17). Proposed 2026-12-13. Amended 2026-12-14 at the
  A4 checkpoint, under the owner's approval conditions 1 and 3, and 2026-12-17 to settle
  every question of the two independent authors, under condition 2 (see "Amendments" at the
  end).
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
when a dataset breaks `ledger-files.v1`. Three rules decide between error and break:

1. **A section 3 check takes precedence.** Where section 3 compares a field, a wrong but
   usable value is a break, even when the contract also states the right value. Example: a
   `REFUND` with `mdr_fee` `1.00` is B3. An empty or dangling reference is not usable: it
   is an error (see "Journals" below).
2. **Every other departure from the contract is an error.** The lists below are complete.
3. **The last list names what is not checked.** Nothing else is skipped in silence.

When a dataset has several violations, any one of them may be reported.

**Files and windows.** The windows follow from `business_calendar.csv`: the period starts 14
days after its first day, and the statement window runs from the period's first day to the
day before its last day. These are errors:
- a missing reference file, or a tolerances file that its JSON Schema rejects;
- a calendar day missing or repeated between the calendar's first and last day;
- gateway day files that do not run without a gap from the period's first day (the last
  file's day is the period's last day), or run past the statement window;
- GL, bank A or bank B month files that are not exactly the months of the statement window;
- MT940 statements that are not exactly the business days of the statement window, once each;
- FX snapshots that are not, for each of USD, EUR and AED, exactly the calendar's business
  days;
- a record out of the order the contract states for its file, in a file whose day or month
  is not its own, or (bank lines, journals) dated outside the statement window.

**Format.** These are errors: a byte-order mark; a wrong line ending; headers, value formats
or enumerations that differ from the contract; a currency that is not INR, USD, EUR or AED;
an id that the contract calls unique and that repeats (`gateway_txn_id`, `bank_ref`,
`journal_id` + `line_no`).

**Reference data.** These are errors:
- a repeated `merchant_id`, `account_id`, `account_code`, `snapshot_id`, rate-card key
  (merchant, method, `effective_from`) or snapshot key (currency, `valid_date`);
- a `snapshot_id` that does not spell its own date and currency, a `mid_rate` that is not
  positive, or a negative `mdr_bps`;
- a bank without exactly one account, or an account that is not INR;
- a `day_type` other than `WEEKEND` on a Saturday or Sunday, `WEEKEND` on another day, or an
  `is_business_day` that is not "`day_type` is `BUSINESS`".

**Gateway rows.** These are errors:
- an unknown merchant, or a `merchant_name` that differs from `merchants.csv`;
- a `business_date` that is not the IST date of `txn_time_utc`;
- a `SALE` with `gross_amount <= 0` or an `original_txn_id`; a `REFUND` with
  `gross_amount >= 0` or no `original_txn_id`;
- a `REFUND` whose `original_txn_id` is not an earlier `SALE` (in `(txn_time_utc,
  gateway_txn_id)` order) of the same merchant and currency, or whose `order_id` is not that
  sale's; a sale refunded more than once; a refund of more than its sale's gross. These are
  rules about the gateway's own data, not differences between ledgers;
- a row with an empty batch id that is not a `REFUND`, or with only one of
  `settlement_batch_id` and `expected_settlement_date`;
- rows of one batch that disagree on merchant, currency, payment method, business date or
  expected settlement date;
- an `expected_settlement_date` that is not `business_date` + the merchant's
  `settlement_cycle_bd` business days.

**Journals.** These are errors:
- an account code or name that is not in `chart_of_accounts.csv`, a `functional_currency`
  other than `INR`, or line numbers that are not 1, 2, ...;
- the lines of one journal disagree on `journal_type`, `posting_date` or `reference`, or a
  journal does not balance (the sum of `functional_amount` is not `0.00`);
- a `GATEWAY_TXN` journal that is not exactly two lines, `1200` then `4000`, with opposite
  amounts and the same currency, `fx_rate` and `fx_snapshot_id`;
- a `SETTLEMENT` journal whose lines are not, in this order: the bank line (an account that
  is some bank's `gl_account_code`, INR); `5100`, `1300` and `1200` in one currency, with
  `1200`'s `fx_rate` and `fx_snapshot_id` empty; and an optional residual on `7100` or
  `1999` in INR, with an amount that is not `0.00`. Lines 1 and 5 carry `fx_rate`
  `1.000000`, no snapshot id, and a `functional_amount` equal to `amount`;
- a line of a `GATEWAY_TXN` journal, or a `5100` or `1300` line, with an empty `fx_rate`; one
  in a foreign currency with an empty `fx_snapshot_id`; or any `fx_snapshot_id` that is not
  in `fx_snapshots.csv`. (A snapshot id that exists but is the wrong one is a break: A4, D3
  or D4.)

**Bank lines.** These are errors:
- an MT940 statement whose `:25:` is not bank A's account, whose `:20:`, `:60F:` and `:62F:`
  dates differ, or whose `:28C:` number does not continue from 1;
- a statement whose closing is not opening plus its lines, or whose opening is not the
  previous closing (the first: the account's `opening_balance`); a bank CSV running balance
  that does not add up in the same way;
- a `:61:` value date that is not its statement's date, an entry date that is not its value
  date, or an `:86:` batch that is not its `:61:` customer reference; a bank CSV
  `booking_date` that is not its `value_date`, an `account_id` that is not bank B's, or a
  `narrative` that is not `SETTLEMENT <batch_id> <merchant_id>`;
- an `amount`, `orig_amount` or applied rate that is not positive;
- a line with some but not all of `orig_currency`, `orig_amount` and the applied rate, an
  `orig_currency` of `INR`, or an INR amount that is not `round_half_even(orig × rate
  applied, 2)`;
- for a batch that exists: a merchant that is not the batch's, or an `orig_currency` that is
  not the batch currency (for an INR batch: an original amount or rate at all);
- a value date that is not a business day.

**Lookups.** A missing reference is never guessed. Lookups are checked for every record,
whether or not a check uses the result, so the outcome does not depend on evaluation order.
These are errors:
- a gateway row with no rate-card row on or before its business date;
- no snapshot on or before the date needed, in the record's currency: a foreign gateway row
  at its business date, a foreign bank line at its value date, a settlement journal with
  foreign `5100` and `1300` lines at its posting date;
- a business, expected settlement, value or posting date outside `business_calendar.csv`.

**Not checked.**
- The batch size (50 to 2000 rows in the contract) and the length of
  `statement_buffer_days`: they are properties of the generator, not reconciliation facts. A
  dataset may hold batches of any size of at least one row, and a short statement window.
- Needless quoting in a CSV, and the free text of `description`: they carry no fact.
- `run/generator.config.yaml`, `run.json`, `manifest/` and `evidence/`: never opened (A4,
  A9), and they need not exist.

### 3. Checks and findings

Notation: for batch *b*, Σgross, Σmdr, Σgst and Σnet sum its gateway rows (batch currency).
*mu(c)* is the number of ISO-4217 minor units of currency *c*, from the `libs/core`
currency table (`get_currency(c).minor_units`), and *unit(c)* = 10^−mu(c) is one minor unit.
*rhe(x, c)* is *x* rounded `ROUND_HALF_EVEN` to mu(c) decimals (section 3.1).
*F(t)* = `rhe(gross(t) × mid, INR)`, with the mid of the snapshot valid at the row's
business date (1 for INR). *mid(d)* is the snapshot valid at date *d*: the latest
`valid_date <= d`. *Contract MDR* is `rhe(gross × rate-card bps / 10⁴, c)` with the rate
card's rate on the business date and *c* the row's currency. *Statutory GST* of an MDR *m*
in currency *c* is `rhe(m × 1800 / 10⁴, c)`. The GST rate (18 %) is statutory and fixed
here; it is not a tolerance.

**Primary record.** When a key has one or more bank lines, its *primary line* is the one
with the lowest `bank_ref`. When it has one or more `SETTLEMENT` journals (or, for a
transaction, `GATEWAY_TXN` journals), its *primary journal* is the one with the lowest
`journal_id`. The comparing checks (A3, A4, C3, C4, C5, D3, D4) look at the primary record
only. Every further record is a duplicate: it raises A2, C2 or D2 and is not otherwise
compared. So a duplicate never hides a discrepancy on the primary record: a duplicated bank
line on a lagged batch gives both C2 and C3 (section 4.5).

A2, C2 and D2 need a gateway row or batch to duplicate. An *orphan* key, whose transaction
or batch is in no gateway file, raises only A5, C6 or D5, however many records it has.

| Id | Check | Condition | Key | Category / sub-type | delta |
|---|---|---|---|---|---|
| A1 | gateway ↔ GL txn journal | a gateway row has no `GATEWAY_TXN` journal | TXN | MISSING_LEG / `missing_gl_leg` | −gross (row ccy) |
| A2 | 〃 | it has *n* ≥ 2 | TXN | DUPLICATE_POSTING / `duplicate_gl_posting` | (n−1) × gross (row ccy) |
| A3 | 〃 | it has at least one, and the primary journal's `1200` amount ≠ gross (more than amount tol) | TXN | UNEXPLAINED_BREAK / `unexplained_amount_delta` | `1200` amount − gross (row ccy) |
| A4 | 〃 | the primary journal's amount is right, but its posting date ≠ business date, its currency ≠ row currency, its `fx_rate`/`fx_snapshot_id` ≠ the snapshot valid at the business date (INR: `1.000000` and no snapshot id), or its `1200` functional amount ≠ rhe(its `1200` amount × its `fx_rate`, INR) | TXN | UNEXPLAINED_BREAK / `unexplained_amount_delta` | null |
| A5 | 〃 | a `GATEWAY_TXN` journal references no gateway row (orphan) | TXN | UNEXPLAINED_BREAK / `unexplained_amount_delta` | Σ `1200` amounts (the journals' currency; null when the key's journals differ in currency) |
| B1 | fees ↔ rate card | a SALE row's `mdr_rate_bps` ≠ rate-card bps, or \|mdr − contract MDR\| > fee tol | BATCH | FEE_OR_TAX_VARIANCE / `mdr_rate_change_unannounced` | Σ over the batch's SALE rows of (mdr + gst) − (contract MDR + its statutory GST) (batch ccy) |
| B2 | GST ↔ statute | a SALE row's MDR is right (bps and amount), and 0 < \|gst − statutory GST(mdr)\| ≤ GST band | TXN | FEE_OR_TAX_VARIANCE / `gst_rounding` | gst − statutory GST (row ccy) |
| B3 | gateway arithmetic | net ≠ gross − mdr − gst; or a SALE with the MDR right but the GST off by more than the band; or a REFUND with non-zero `mdr_rate_bps`, mdr or gst | TXN | UNEXPLAINED_BREAK / `unexplained_amount_delta` | net − expected net (SALE: gross − contract MDR − its statutory GST; REFUND: gross) (row ccy) |
| C1 | batch ↔ bank | a batch has no bank line | BATCH | MISSING_LEG / `missing_bank_leg` | −Σnet (batch ccy) |
| C2 | 〃 | it has *n* ≥ 2 | BATCH | DUPLICATE_POSTING / `duplicate_bank_line` | Σ line amounts − the primary line's amount (INR) |
| C3 | 〃 | it has a line, and \|delta_days\| of the primary line > date tol | BATCH | TIMING_DIFFERENCE / same month: `settlement_lag_T+2`; different month: `settlement_lag_cross_month` | `delta_days` (see 4.3) |
| C4 | 〃 | foreign batch, and the primary line has \|amount − orig × mid(value date)\| × 10⁴ > fx tol × orig × mid(value date) | BATCH | FX_VARIANCE / `fx_spread_beyond_tolerance` | amount − rhe(orig × mid(value date), INR) (INR) |
| C5 | 〃 | the primary line has \|received − Σnet\| > amount tol, where received = `orig_amount` (foreign) or `amount` (INR) | BATCH | attributed (check E): AMOUNT_MISMATCH / `partial_refund_netted`; otherwise UNEXPLAINED_BREAK / `unexplained_amount_delta` | received − Σnet (batch ccy) |
| C6 | 〃 | a bank line's `settlement_ref` is no batch (orphan) | BATCH | UNEXPLAINED_BREAK / `unexplained_amount_delta` | Σ line amounts (INR) |
| C7 | 〃 | the primary line is at a bank (A: MT940, B: CSV) other than the merchant's `bank` | BATCH | UNEXPLAINED_BREAK / `unexplained_amount_delta` | null |
| D1 | batch ↔ GL settlement journal | a batch has no `SETTLEMENT` journal | BATCH | MISSING_LEG / `missing_gl_leg` | −Σnet (batch ccy) |
| D2 | 〃 | it has *n* ≥ 2 | BATCH | DUPLICATE_POSTING / `duplicate_gl_posting` | Σ of the journals' bank-line (line 1) amounts − the primary journal's (INR) |
| D3 | 〃 | foreign batch, and the primary journal's `5100` line is in the batch currency but its `fx_snapshot_id` ≠ the batch currency's snapshot valid at its posting date | BATCH | FX_VARIANCE / `fx_snapshot_mismatch` | Σ functional of `5100`+`1300` − Σ rhe(amount × mid(posting date), INR), each line rounded separately (INR); `fx_snapshot_id` = the id used |
| D4 | 〃 | the primary journal differs from the expected journal in anything else (list below) | BATCH | UNEXPLAINED_BREAK / `unexplained_amount_delta` | null |
| D5 | 〃 | a `SETTLEMENT` journal's reference is no batch (orphan) | BATCH | UNEXPLAINED_BREAK / `unexplained_amount_delta` | Σ of the journals' bank-line amounts (INR) |
| E1 | unbatched refunds | an unbatched REFUND is not attributed (check E) | TXN | UNEXPLAINED_BREAK / `unexplained_amount_delta` | gross (row ccy) |

**D4: the expected settlement journal** of batch *b*, with primary journal *s*:
- If the batch has a bank line, *s* posts on the primary line's value date, and *s*'s bank
  line amount equals the primary line's amount (within amount tol, INR).
- *s*'s bank line uses the `gl_account_code` of the merchant's bank (`merchants.csv` →
  `bank_accounts.csv`).
- *s*'s `5100`, `1300` and `1200` lines are in the batch currency.
- `5100` = Σmdr, `1300` = Σgst and `1200` = −Σgross (amounts, within amount tol, batch
  ccy). `1200` functional = −Σ F(t) (within amount tol, INR). Σ runs over the batch's
  gateway rows, whatever was posted for them: a missing, duplicated or wrong `GATEWAY_TXN`
  journal is a finding on its own `TXN` key and does not move the expected settlement.
- `5100` and `1300` carry the same `fx_rate` and `fx_snapshot_id`. Each line's functional
  amount = rhe(amount × `fx_rate`, INR). For INR: rate `1.000000`, no snapshot.
  For foreign: `fx_rate` = the `mid_rate` of the snapshot named by `fx_snapshot_id`.
- A residual line, when present, is on `1999` for an INR batch and on `7100` for a foreign
  batch.
- When `5100` is in the batch currency, its snapshot id being other than the one valid at
  the posting date is D3 and does not by itself raise D4. A `1300` whose rate or snapshot id
  differs from the `5100` line's is always D4.

**What D4 produces** (condition 3). A D4 finding is always category `UNEXPLAINED_BREAK`,
sub-type `unexplained_amount_delta` (the fallback sub-type, section "Consequences"), key
`BATCH:<b>`, and `delta_amount`, `delta_currency`, `delta_days` and `fx_snapshot_id` all
null. The reasons:

- D4 is the residual consistency check of the GL settlement journal. When it fires, the
  journal disagrees with the batch, the bank line or the reference data, but no rule
  attributes the difference to an identified record. That is the definition of
  UNEXPLAINED_BREAK rather than AMOUNT_MISMATCH (plan D2).
- Its conditions can hold several at once (a wrong date and a wrong amount), so no single
  delta is defined. The delta is null and is never a guessed amount.

**A credit at the wrong bank** is C7, not D4: the cash is in an account where the merchant's
money does not belong, whatever the GL says. Its delta is null because no amount is missing.
If the journal follows the cash to the wrong bank's account, C7 and D4 both fire; if it
books the merchant's own bank, C7 fires alone.

Under C-2 D4 ranks last. When any other finding shares its key, D4 appears only in
`contributing_findings` (section 4.1). Downstream (plan A7), an UNEXPLAINED_BREAK never
gets an automatic write action; it is escalated to a human.

**Residual accounts and account 1999** (condition 3). In the generator's chart of
accounts (`reference/chart_of_accounts.csv`), `1999 Suspense` has `account_type` **`ASSET`**,
and `7100 Realised FX gain/loss` has `account_type` `EXPENSE`. A settlement journal's line 5
posts the functional residual: to `1999` for an INR batch and to `7100` for a foreign batch.
In a clean INR batch the residual is zero and line 5 is absent. `partial_refund_netted`
leaves +*r* there: a debit on an asset account, i.e. an amount the gateway withheld and
the ERP has not yet cleared. Only D4 reads line 5, and only its account, never its amount:
the amount follows from the journal balancing (a contract rule, section 2). The account
class is fixed here because the adjusting journals of later layers (plan A7) post against
1999 and depend on its sign convention.

**Check E: attribution of unbatched refunds.** For each C5 finding, look for unbatched
REFUND rows *u* with the batch's merchant and currency and `gross(u)` = the C5 delta,
exactly. The finding is *attributed* to *u* when there is exactly one such *u*, and *u*
matches no other C5 finding. An attributed refund belongs to its batch's break; every other
unbatched refund is an E1 finding.

#### 3.1 Rounding and exactness (condition 3)

There is one rounding mode: **`ROUND_HALF_EVEN`**, at the minor units of the currency of
the rounded amount. It is the mode of `libs/core` (`ledgerproof.core.money.HALF_EVEN`, the
default `RoundingPolicy`, used by `Money.rounded`) and of the generator's fee and FX
arithmetic. Python implementations use `decimal.ROUND_HALF_EVEN`; the reference SQL uses
DuckDB's `round_even` (section 6).

Rounding happens in these places, and nowhere else:

| Where | Expression | Currency |
|---|---|---|
| Contract MDR | rhe(gross × bps / 10⁴, c) | row |
| Statutory GST | rhe(mdr × 1800 / 10⁴, c) | row |
| F(t) (D4) | rhe(gross × mid, INR) | INR |
| A4 functional check | rhe(`1200` amount × `fx_rate`, INR) | INR |
| C4 delta (FX) | amount − **rhe(orig × mid(value date), INR)** | INR |
| D3 delta (FX) | Σ over `5100`, `1300` of (functional − **rhe(amount × mid(posting date), INR)**); each line rounded before summing | INR |
| D4 functional checks | rhe(amount × `fx_rate`, INR) for `5100` and `1300` | INR |

Everything else is exact. Sums and differences of amounts are exact. Every product above is
computed without loss before it is rounded (`libs/core`'s `MONEY_CONTEXT` traps `Inexact`
and `Rounded`). Tolerance comparisons never round: C4 compares
\|amount − orig × mid\| × 10⁴ with fx tol × orig × mid exactly. The FX deltas of C4 and D3
are differences of 2-decimal INR amounts, so they are themselves exact at 2 decimals.

#### 3.2 Tolerances are per currency (condition 3)

Every tolerance counted in minor units is converted with the minor unit of the currency of
the amounts it compares: tol × unit(c).

| Tolerance | Check | Currency *c* |
|---|---|---|
| `amount_tolerance_minor_units` | A3 | row |
| 〃 | C5 | batch |
| 〃 | D4: bank line amount | INR |
| 〃 | D4: `5100`, `1300`, `1200` amounts | batch |
| 〃 | D4: `1200` functional amount against −Σ F(t) | INR |
| `fee_tolerance_minor_units` | B1, B2, B3 | row |
| `gst_rounding_band_minor_units` | B2, B3: the GST band is band × unit(row currency) | row |

The checks inside one journal line, functional = rhe(amount × `fx_rate`, INR) in A4 and D4,
are exact: both sides come from the same line. They use the line's own amount, so an amount
difference that the tolerance accepts does not come back as a functional one.

The ledger-files.v1 currencies (INR, USD, EUR, AED) all have 2 minor units, so today one
minor unit is 0.01 in every currency and the default GST band is 0.01. A later contract
version that admits JPY (0 minor units) or KWD (3) changes the band to 1 or 0.001 without
changing this ADR.

### 4. Classification

#### 4.1 One break per key, with all its findings

Group findings by `break_key`. Order a key's findings by category in C-2 order
(DUPLICATE_POSTING, MISSING_LEG, TIMING_DIFFERENCE, FX_VARIANCE, FEE_OR_TAX_VARIANCE,
AMOUNT_MISMATCH, UNEXPLAINED_BREAK), and within a category by check, in table order
A1 … E1. The first is the **winning finding**. The break's `category`, `subtype`,
`delta_amount`, `delta_currency`, `delta_days` and `fx_snapshot_id` are all the winner's. So
the break's `delta_days` is null unless C3 wins, and its `fx_snapshot_id` is null unless D3
wins; a losing C3 or D3 keeps its own values in `contributing_findings`.

**The break keeps every finding** (condition 1). `contributing_findings` lists all of the
key's findings, winner first, in that order. No finding is dropped. So when the winner
explains a break only in part, the rest stays visible: an investigator sees a duplicated
bank line *and* the lag of the original.

A check yields at most one finding per key, so the check id identifies a finding within its
break. Each element of `contributing_findings` has `check_id` (`A1` … `E1`), `category`,
`subtype`, `delta_amount`, `delta_currency`, `delta_days` and `fx_snapshot_id`, as section
3 defines them for that check.

Example: a missing bank leg yields C1 and D1, both MISSING_LEG. C1 is earlier, so the
break is `missing_bank_leg`, and its `contributing_findings` are [C1, D1].

#### 4.2 Records of a break: the key's whole footprint

| Key | `gateway_txn_ids` | `bank_line_refs` | `gl_line_refs` (`journal_id:line_no`) |
|---|---|---|---|
| `TXN:t` | `[t]` if *t* is a gateway row, else `[]` | `[]` | every line of every `GATEWAY_TXN` journal whose reference is *t* |
| `BATCH:b` | every gateway row of *b*, plus a refund attributed to *b* | every bank line whose `settlement_ref` is *b* | every line of every `SETTLEMENT` journal whose reference is *b* |

Each list is sorted ascending. These refs describe the key, not the cause, so two
implementations cannot disagree about which records were "involved".

#### 4.3 Other fields

- `batch_id`: names a batch of the gateway files, or is null. *b* for `BATCH:b`; the row's
  `settlement_batch_id` for `TXN:t` (null for an unbatched refund). Null for every orphan
  key, `TXN` or `BATCH`; the unknown reference is in `break_key`.
- `valid_date`: for `TXN`, the row's business date (orphan: the earliest posting date of
  its journals). For `BATCH`, the batch's expected settlement date (orphan: the earliest of
  all its bank lines' value dates and all its journals' posting dates). C-8 converts a
  break's delta at the snapshot valid on this date.
- `delta_amount`, `delta_currency`: exact decimals at the currency's minor units and the
  currency stated in the table, or both null.
- `delta_days` (of a finding): C3 only. It is the signed count of business days from the expected date
  *E* to the primary line's value date *V*: the number of business days *d* with
  min(*E*,*V*) < *d* ≤ max(*E*,*V*), negative when *V* < *E*.
- `fx_snapshot_id` (of a finding): D3 only.
- `contributing_findings`: section 4.1.

#### 4.4 Tolerances (`run/tolerances.config.yaml`)

Section 3.2 gives the currency of each minor unit.

| Key | Default | Applies to | Rule |
|---|---|---|---|
| `amount_tolerance_minor_units` | 0 | A3, C5, D4 | a difference counts when \|a − b\| > tol × unit(c) |
| `fee_tolerance_minor_units` | 0 | B1, B2, B3 | the MDR is "right" when the bps match and \|mdr − contract MDR\| ≤ tol × unit(c) |
| `gst_rounding_band_minor_units` | 1 | B2, B3 | 0 < \|Δgst\| ≤ band × unit(c) is B2; more is B3 |
| `fx_tolerance_bps` | 25 | C4 | clean when \|amount − orig × mid\| × 10⁴ ≤ tol × orig × mid, exact (no rounding). Exactly 25 bps is clean. |
| `settlement_date_tolerance_bd` | 0 | C3 | a timing finding when \|delta_days\| > tol |

#### 4.5 Collisions: two batch-level patterns on one batch (informative)

This section follows from sections 3 and 4.1; it adds no rule. It lists, for every pair of
the 8 batch-level patterns of section 5, what one batch carrying both yields. The oracle's
tests and the SQL-vs-oracle differential test pin every row. The generator never builds
these (G1); real ledgers can.

Each pattern alone yields: `settlement_lag_T+2` (T2) and `settlement_lag_cross_month` (XM):
C3. `mdr_rate_change_unannounced` (MDR): B1. `fx_spread_beyond_tolerance` (FXS): C4.
`fx_snapshot_mismatch` (FXN): D3. `duplicate_bank_line` (DUPB): C2. `missing_bank_leg`
(MBL): C1 and D1. `partial_refund_netted` (PRN): C5, attributed.

A pair *can share a key* when both edits can exist on one batch: they do not set the same
field to different values, and neither removes a record the other edits. The generator's
eligibility rules (INR-only, foreign-only) do not decide this, because real ledgers are not
bound by them, so MDR and PRN are also paired with the FX patterns on a foreign batch.

| # | Pair | Batch | `contributing_findings` (winner first) | Break: category / sub-type |
|---|---|---|---|---|
| 1 | T2 + MDR | INR | C3, B1 | TIMING_DIFFERENCE / `settlement_lag_T+2` |
| 2 | T2 + FXS | foreign | C3, C4 | TIMING_DIFFERENCE / `settlement_lag_T+2` |
| 3 | T2 + FXN | foreign | C3, D3 | TIMING_DIFFERENCE / `settlement_lag_T+2` |
| 4 | T2 + DUPB | any | C2, C3 | DUPLICATE_POSTING / `duplicate_bank_line` |
| 5 | T2 + PRN | INR | C3, C5 | TIMING_DIFFERENCE / `settlement_lag_T+2` |
| 6 | XM + MDR | INR | C3, B1 | TIMING_DIFFERENCE / `settlement_lag_cross_month` |
| 7 | XM + FXS | foreign | C3, C4 | TIMING_DIFFERENCE / `settlement_lag_cross_month` |
| 8 | XM + FXN | foreign | C3, D3 | TIMING_DIFFERENCE / `settlement_lag_cross_month` |
| 9 | XM + DUPB | any | C2, C3 | DUPLICATE_POSTING / `duplicate_bank_line` |
| 10 | XM + PRN | INR | C3, C5 | TIMING_DIFFERENCE / `settlement_lag_cross_month` |
| 11 | MDR + FXS | foreign | C4, B1 | FX_VARIANCE / `fx_spread_beyond_tolerance` |
| 12 | MDR + FXN | foreign | D3, B1 | FX_VARIANCE / `fx_snapshot_mismatch` |
| 13 | MDR + DUPB | INR | C2, B1 | DUPLICATE_POSTING / `duplicate_bank_line` |
| 14 | MDR + MBL | INR | C1, D1, B1 | MISSING_LEG / `missing_bank_leg` |
| 15 | MDR + PRN | INR | B1, C5 | FEE_OR_TAX_VARIANCE / `mdr_rate_change_unannounced` |
| 16 | FXS + FXN | foreign | C4, D3 | FX_VARIANCE / `fx_spread_beyond_tolerance` (same category: C4 is the earlier check) |
| 17 | FXS + DUPB | foreign | C2, C4 | DUPLICATE_POSTING / `duplicate_bank_line` |
| 18 | FXS + PRN | foreign | C4, C5 | FX_VARIANCE / `fx_spread_beyond_tolerance` |
| 19 | FXN + DUPB | foreign | C2, D3 | DUPLICATE_POSTING / `duplicate_bank_line` |
| 20 | FXN + PRN | foreign | D3, C5 | FX_VARIANCE / `fx_snapshot_mismatch` |
| 21 | DUPB + PRN | INR | C2, C5 | DUPLICATE_POSTING / `duplicate_bank_line` |

In every row, the C5 finding is attributed (AMOUNT_MISMATCH / `partial_refund_netted`), and
the refund is in the break's `gateway_txn_ids`. With DUPB, the duplicate line is a copy of
the primary line as the other pattern left it.

The other 7 pairs cannot share a key:

| Pair | Why |
|---|---|
| T2 + XM | Both set the one value date. |
| MBL + T2, MBL + XM, MBL + FXS, MBL + DUPB | MBL removes the bank line the other edits or copies. |
| MBL + FXN | MBL removes the settlement journal FXN edits. |
| MBL + PRN | With no bank credit there is nothing to net the refund into: the refund is an E1 finding under its own `TXN` key, and the batch's break is MBL alone. |

The 4 transaction-level patterns pair up the same way on one SALE row *t* (key `TXN:t`).
`gst_rounding` (GSTR) yields B2; `duplicate_gl_posting` (DUPG) A2; `missing_gl_leg` (MGL)
A1; `unexplained_amount_delta` (UNX) A3.

| # | Pair | `contributing_findings` (winner first) | Break: category / sub-type |
|---|---|---|---|
| 22 | GSTR + MGL | A1, B2 | MISSING_LEG / `missing_gl_leg` |
| 23 | GSTR + DUPG | A2, B2 | DUPLICATE_POSTING / `duplicate_gl_posting` |
| 24 | GSTR + UNX | B2, A3 | FEE_OR_TAX_VARIANCE / `gst_rounding` |
| 25 | DUPG + UNX | A2, A3 | DUPLICATE_POSTING / `duplicate_gl_posting` (the primary journal carries gross + δ; the duplicate is its copy) |

MGL + DUPG and MGL + UNX cannot share a key: MGL removes the journal the other copies or
edits.

### 5. The 12 sub-types (the injection contract)

Each sub-type maps to exactly one category. The table also fixes what the generator
injects, so that exactly one break with exactly these fields appears.

| Sub-type | Category | Key | Found by | Injection (generator) | Eligible targets | delta |
|---|---|---|---|---|---|---|
| settlement_lag_T+2 | TIMING_DIFFERENCE | BATCH | C3 (same month) | bank value date = expected + 2 bd; the bank line, FX conversion and GL settlement all use that date | expected + 2 bd is in the expected date's month and in the statement window | `delta_days` = +2 |
| settlement_lag_cross_month | TIMING_DIFFERENCE | BATCH | C3 (other month) | value date = expected + *k* bd, *k* ∈ 1..3, in a later month; as above | some *k* ∈ 1..3 crosses the month, inside the window | `delta_days` = +*k* |
| mdr_rate_change_unannounced | FEE_OR_TAX_VARIANCE | BATCH | B1 | every SALE row charged contract bps + Δ, Δ ∈ 15..60 bps, not in the rate card; MDR, GST and net recomputed, and the bank and GL follow the rows | INR batch | Σ(mdr + gst) − Σ(contract MDR + its GST), INR |
| gst_rounding | FEE_OR_TAX_VARIANCE | TXN | B2 | gst = statutory GST ± 0.01, net adjusted; the bank and GL follow | SALE row with statutory GST ≥ 0.01 | ±0.01, row currency |
| fx_spread_beyond_tolerance | FX_VARIANCE | BATCH | C4 | bank rate = mid(value date) × (1 − *s*), *s* ∈ 75..300 bps | foreign batch | bank INR − rhe(orig × mid, INR), INR |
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
- **G5.** The manifest records each break's `contributing_findings`: exactly the "Found by"
  checks, so [C1, D1] for `missing_bank_leg` and one finding for every other sub-type.

### 6. Reference SQL (DuckDB 2.0.1)

The rules above, as one executable script, run from the dataset root. It is the
normative statement of every rule (A4), and the L03 matcher starts from it. The L00 oracle
is an independent plain-Python implementation of the same rules. Three DuckDB traps the
script avoids, because any one would break I-1:

- `round(DECIMAL, n)` rounds half away from zero. The script uses `round_even`, checked
  against Python `Decimal` `ROUND_HALF_EVEN` on 20,000 values, all ties included.
- `DECIMAL / DECIMAL` returns `DOUBLE`. The script never divides: basis points are
  multiplied by `0.0001`.
- `round_even` needs a constant precision, so per-currency rounding dispatches on the
  minor units in a `CASE`. DuckDB types a `CASE` whose branches are DECIMALs of different
  scales as `DECIMAL(38,0)`, which turns 2.345 into 2. Every branch is therefore cast to
  `DECIMAL(38,10)`.

Contract violations (section 2) are not re-checked here; an unknown currency raises. The
script may therefore rely on every section 2 rule, for example that `fx_rate` is never empty
where a check reads it.

```sql
-- 6.1 Settings: tolerances from run/tolerances.config.yaml; GST is statutory (section 3).
SET VARIABLE fx_tolerance_bps = 25;
SET VARIABLE amount_tolerance_minor_units = 0;
SET VARIABLE settlement_date_tolerance_bd = 0;
SET VARIABLE gst_rounding_band_minor_units = 1;
SET VARIABLE fee_tolerance_minor_units = 0;
SET VARIABLE gst_bps = 1800;

-- ISO-4217 minor units of the ledger-files.v1 currencies (the libs/core currency table).
CREATE MACRO minor_units(ccy) AS CASE ccy
  WHEN 'INR' THEN 2 WHEN 'USD' THEN 2 WHEN 'EUR' THEN 2 WHEN 'AED' THEN 2
  ELSE error('currency outside ledger-files.v1: ' || ccy) END;
-- rhe(x, ccy): ROUND_HALF_EVEN at the currency's minor units, exact on DECIMAL (3.1).
CREATE MACRO money(x, ccy) AS CASE minor_units(ccy)
  WHEN 0 THEN round_even(x, 0)::DECIMAL(38,10)
  WHEN 2 THEN round_even(x, 2)::DECIMAL(38,10)
  WHEN 3 THEN round_even(x, 3)::DECIMAL(38,10) END;
CREATE MACRO minor_unit(ccy) AS
  (CASE minor_units(ccy) WHEN 0 THEN 1 WHEN 2 THEN 0.01 WHEN 3 THEN 0.001 END)::DECIMAL(38,10);
CREATE MACRO bps(n) AS n * 0.0001;  -- exact; never divide DECIMALs
CREATE MACRO statutory_gst(mdr, ccy) AS money(mdr * bps(getvariable('gst_bps')), ccy);
CREATE MACRO amount_tol(ccy) AS getvariable('amount_tolerance_minor_units') * minor_unit(ccy);
CREATE MACRO fee_tol(ccy) AS getvariable('fee_tolerance_minor_units') * minor_unit(ccy);
CREATE MACRO gst_band(ccy) AS getvariable('gst_rounding_band_minor_units') * minor_unit(ccy);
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

CREATE TABLE merchant_bank AS  -- merchant -> its bank and the GL code of that bank's account
SELECT m.merchant_id, a.bank, a.gl_account_code
FROM read_csv('reference/merchants.csv', header = true, all_varchar = true) m
JOIN read_csv('reference/bank_accounts.csv', header = true, all_varchar = true) a USING (bank);

CREATE TABLE mt940_tag AS  -- every MT940 line with its position in the file
SELECT filename, unnest(tags) AS tag, unnest(range(1, len(tags) + 1)) AS n
FROM (SELECT filename, string_split(content, chr(13) || chr(10)) AS tags
      FROM read_text('ledgers/bank/bank_a_*.mt940'));

CREATE TABLE bank_line AS
SELECT 'A_MT940' AS bank, regexp_extract(t.tag, '//(BRA[0-9]{11})$', 1) AS bank_ref,
       strptime(substr(t.tag, 5, 6), '%y%m%d')::DATE AS value_date,
       replace(regexp_extract(t.tag, 'C([0-9]+,[0-9]{2})NTRF', 1), ',', '.')::DECIMAL(38,10) AS amount,
       regexp_extract(t.tag, 'NTRF(SB[0-9]{8})//', 1) AS settlement_ref,
       nullif(regexp_extract(i.tag, '/ORIG/([A-Z]{3}) ', 1), '') AS orig_currency,
       nullif(regexp_extract(i.tag, '/ORIG/[A-Z]{3} ([0-9]+\.[0-9]{2})/', 1), '')::DECIMAL(38,10) AS orig_amount
FROM mt940_tag t JOIN mt940_tag i ON i.filename = t.filename AND i.n = t.n + 1  -- :61: then its :86:
WHERE t.tag LIKE ':61:%'
UNION ALL
SELECT 'B_CSV', bank_ref, value_date::DATE, amount::DECIMAL(38,10), settlement_ref,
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
       money(g.gross * bps(r.mdr_bps), g.currency) AS contract_mdr
FROM gateway g
ASOF LEFT JOIN rate_cards r
  ON g.merchant_id = r.merchant_id AND g.payment_method = r.payment_method
 AND g.business_date >= r.effective_from
ASOF LEFT JOIN fx_snapshots f ON g.currency = f.currency AND g.business_date >= f.valid_date;

CREATE TABLE batch AS
SELECT batch_id, any_value(merchant_id) AS merchant_id, any_value(currency) AS currency,
       any_value(expected_date) AS expected_date, sum(gross) AS gross, sum(mdr) AS mdr,
       sum(gst) AS gst, sum(net) AS net, sum(money(gross * txn_mid, 'INR')) AS functional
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
       any_value(currency) FILTER (WHERE line_no = 2) AS currency,
       any_value(amount) FILTER (WHERE account_code = '5100') AS mdr,
       any_value(functional) FILTER (WHERE account_code = '5100') AS mdr_functional,
       any_value(fx_rate) FILTER (WHERE account_code = '5100') AS mdr_rate,
       any_value(fx_snapshot_id) FILTER (WHERE account_code = '5100') AS mdr_snapshot,
       any_value(amount) FILTER (WHERE account_code = '1300') AS gst,
       any_value(functional) FILTER (WHERE account_code = '1300') AS gst_functional,
       any_value(fx_rate) FILTER (WHERE account_code = '1300') AS gst_rate,
       any_value(fx_snapshot_id) FILTER (WHERE account_code = '1300') AS gst_snapshot,
       any_value(amount) FILTER (WHERE line_no = 4) AS clearing,
       any_value(functional) FILTER (WHERE line_no = 4) AS clearing_functional,
       any_value(account_code) FILTER (WHERE line_no = 5) AS residual_account
FROM gl WHERE journal_type = 'SETTLEMENT' GROUP BY journal_id, reference;

CREATE TABLE primary_bank_line AS  -- per reference, the lowest bank_ref + the mid at its value date
SELECT l.*, f.mid_rate AS value_mid
FROM (SELECT * FROM bank_line
      QUALIFY row_number() OVER (PARTITION BY settlement_ref ORDER BY bank_ref) = 1) l
ASOF LEFT JOIN fx_snapshots f ON l.orig_currency = f.currency AND l.value_date >= f.valid_date;

CREATE TABLE primary_journal AS  -- per batch, the settlement journal with the lowest journal_id
SELECT * FROM settlement_journal
QUALIFY row_number() OVER (PARTITION BY batch_id ORDER BY journal_id) = 1;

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

INSERT INTO findings  -- A3 amount, A4 anything else about the primary journal
SELECT CASE WHEN abs(j.amount - t.gross) > amount_tol(t.currency) THEN 'A3' ELSE 'A4' END,
       CASE WHEN abs(j.amount - t.gross) > amount_tol(t.currency) THEN 3 ELSE 4 END,
       'TXN:' || t.txn_id, 'TXN', 'UNEXPLAINED_BREAK', 'unexplained_amount_delta', t.batch_id,
       t.business_date,
       CASE WHEN abs(j.amount - t.gross) > amount_tol(t.currency) THEN j.amount - t.gross END,
       CASE WHEN abs(j.amount - t.gross) > amount_tol(t.currency) THEN t.currency END, NULL, NULL
FROM txn t
JOIN (SELECT * FROM txn_journal
      QUALIFY row_number() OVER (PARTITION BY reference ORDER BY journal_id) = 1) j
  ON j.reference = t.txn_id
WHERE abs(j.amount - t.gross) > amount_tol(t.currency)
   OR j.posting_date <> t.business_date
   OR j.currency <> t.currency
   OR j.fx_rate <> t.txn_mid
   OR j.fx_snapshot_id IS DISTINCT FROM (CASE WHEN t.currency = 'INR' THEN NULL ELSE t.txn_snapshot_id END)
   OR j.functional <> money(j.amount * j.fx_rate, 'INR');

INSERT INTO findings  -- A5 orphan txn journal
SELECT 'A5', 5, 'TXN:' || j.reference, 'TXN', 'UNEXPLAINED_BREAK', 'unexplained_amount_delta',
       NULL, min(j.posting_date),
       CASE WHEN count(DISTINCT j.currency) = 1 THEN sum(j.amount) END,
       CASE WHEN count(DISTINCT j.currency) = 1 THEN any_value(j.currency) END, NULL, NULL
FROM txn_journal j WHERE j.reference NOT IN (SELECT txn_id FROM txn) GROUP BY j.reference;
```

```sql
-- 6.5 B: gateway fees <-> rate card and statutory GST.
INSERT INTO findings  -- B1 MDR off contract, one finding per batch
SELECT 'B1', 6, 'BATCH:' || t.batch_id, 'BATCH', 'FEE_OR_TAX_VARIANCE',
       'mdr_rate_change_unannounced', t.batch_id, any_value(t.expected_date),
       sum(t.mdr + t.gst - t.contract_mdr - statutory_gst(t.contract_mdr, t.currency)),
       any_value(t.currency), NULL, NULL
FROM txn t WHERE t.txn_type = 'SALE' AND t.batch_id IS NOT NULL
GROUP BY t.batch_id
HAVING bool_or(t.mdr_bps <> t.contract_bps OR abs(t.mdr - t.contract_mdr) > fee_tol(t.currency));

INSERT INTO findings  -- B2 GST rounding (MDR right, GST within the band)
SELECT 'B2', 7, 'TXN:' || t.txn_id, 'TXN', 'FEE_OR_TAX_VARIANCE', 'gst_rounding', t.batch_id,
       t.business_date, t.gst - statutory_gst(t.mdr, t.currency), t.currency, NULL, NULL
FROM txn t
WHERE t.txn_type = 'SALE' AND t.mdr_bps = t.contract_bps
  AND abs(t.mdr - t.contract_mdr) <= fee_tol(t.currency)
  AND t.gst <> statutory_gst(t.mdr, t.currency)
  AND abs(t.gst - statutory_gst(t.mdr, t.currency)) <= gst_band(t.currency);

INSERT INTO findings  -- B3 gateway arithmetic
SELECT 'B3', 8, 'TXN:' || t.txn_id, 'TXN', 'UNEXPLAINED_BREAK', 'unexplained_amount_delta',
       t.batch_id, t.business_date,
       t.net - CASE WHEN t.txn_type = 'SALE'
                    THEN t.gross - t.contract_mdr - statutory_gst(t.contract_mdr, t.currency)
                    ELSE t.gross END,
       t.currency, NULL, NULL
FROM txn t
WHERE t.net <> t.gross - t.mdr - t.gst
   OR (t.txn_type = 'SALE' AND t.mdr_bps = t.contract_bps
       AND abs(t.mdr - t.contract_mdr) <= fee_tol(t.currency)
       AND abs(t.gst - statutory_gst(t.mdr, t.currency)) > gst_band(t.currency))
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

INSERT INTO findings  -- C3 timing (primary line)
SELECT 'C3', 11, 'BATCH:' || b.batch_id, 'BATCH', 'TIMING_DIFFERENCE',
       CASE WHEN date_trunc('month', l.value_date) = date_trunc('month', b.expected_date)
            THEN 'settlement_lag_T+2' ELSE 'settlement_lag_cross_month' END,
       b.batch_id, b.expected_date, NULL, NULL, d.delta_days, NULL
FROM batch b JOIN primary_bank_line l ON l.settlement_ref = b.batch_id,
LATERAL (SELECT (sign(l.value_date - b.expected_date) * count(*))::INTEGER AS delta_days
         FROM business_calendar c
         WHERE c.is_business_day AND c.day > least(l.value_date, b.expected_date)
           AND c.day <= greatest(l.value_date, b.expected_date)) d
WHERE abs(d.delta_days) > getvariable('settlement_date_tolerance_bd');

INSERT INTO findings  -- C4 FX spread beyond tolerance (primary line)
SELECT 'C4', 12, 'BATCH:' || b.batch_id, 'BATCH', 'FX_VARIANCE', 'fx_spread_beyond_tolerance',
       b.batch_id, b.expected_date, l.amount - money(l.orig_amount * l.value_mid, 'INR'), 'INR',
       NULL, NULL
FROM batch b JOIN primary_bank_line l ON l.settlement_ref = b.batch_id
WHERE b.currency <> 'INR'
  AND abs(l.amount - l.orig_amount * l.value_mid) * 10000
      > getvariable('fx_tolerance_bps') * l.orig_amount * l.value_mid;

CREATE TABLE amount_delta AS  -- C5 candidates: received (batch currency) - batch net
SELECT b.batch_id, b.merchant_id, b.currency, b.expected_date,
       coalesce(l.orig_amount, l.amount) - b.net AS delta
FROM batch b JOIN primary_bank_line l ON l.settlement_ref = b.batch_id
WHERE abs(coalesce(l.orig_amount, l.amount) - b.net) > amount_tol(b.currency);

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

INSERT INTO findings  -- C7 credited at a bank that is not the merchant's (primary line)
SELECT 'C7', 15, 'BATCH:' || b.batch_id, 'BATCH', 'UNEXPLAINED_BREAK',
       'unexplained_amount_delta', b.batch_id, b.expected_date, NULL, NULL, NULL, NULL
FROM batch b JOIN primary_bank_line l ON l.settlement_ref = b.batch_id
JOIN merchant_bank m ON m.merchant_id = b.merchant_id
WHERE l.bank <> m.bank;
```

```sql
-- 6.7 D: batch <-> SETTLEMENT journals (reference = batch_id).
INSERT INTO findings  -- D1 missing
SELECT 'D1', 16, 'BATCH:' || b.batch_id, 'BATCH', 'MISSING_LEG', 'missing_gl_leg', b.batch_id,
       b.expected_date, -b.net, b.currency, NULL, NULL
FROM batch b WHERE b.batch_id NOT IN (SELECT batch_id FROM settlement_journal);

INSERT INTO findings  -- D2 duplicate
SELECT 'D2', 17, 'BATCH:' || b.batch_id, 'BATCH', 'DUPLICATE_POSTING', 'duplicate_gl_posting',
       b.batch_id, any_value(b.expected_date),
       sum(s.bank_amount) - arg_min(s.bank_amount, s.journal_id), 'INR', NULL, NULL
FROM batch b JOIN settlement_journal s USING (batch_id)
GROUP BY b.batch_id HAVING count(*) > 1;

INSERT INTO findings  -- D3 FX snapshot mismatch (primary journal)
SELECT 'D3', 18, 'BATCH:' || b.batch_id, 'BATCH', 'FX_VARIANCE', 'fx_snapshot_mismatch',
       b.batch_id, b.expected_date,
       s.mdr_functional + s.gst_functional
         - money(s.mdr * f.mid_rate, 'INR') - money(s.gst * f.mid_rate, 'INR'),
       'INR', NULL, s.mdr_snapshot
FROM batch b JOIN primary_journal s USING (batch_id)
ASOF JOIN fx_snapshots f ON f.currency = b.currency AND s.posting_date >= f.valid_date
WHERE b.currency <> 'INR' AND s.currency = b.currency AND s.mdr_snapshot <> f.snapshot_id;

INSERT INTO findings  -- D4 anything else differs from the expected settlement journal
SELECT 'D4', 19, 'BATCH:' || b.batch_id, 'BATCH', 'UNEXPLAINED_BREAK',
       'unexplained_amount_delta', b.batch_id, b.expected_date, NULL, NULL, NULL, NULL
FROM batch b
JOIN primary_journal s USING (batch_id)
JOIN merchant_bank g ON g.merchant_id = b.merchant_id
LEFT JOIN primary_bank_line l ON l.settlement_ref = b.batch_id
LEFT JOIN fx_snapshots f ON f.snapshot_id = s.mdr_snapshot
WHERE s.posting_date <> l.value_date
   OR abs(s.bank_amount - l.amount) > amount_tol('INR')
   OR s.bank_account <> g.gl_account_code
   OR s.currency <> b.currency
   OR abs(s.mdr - b.mdr) > amount_tol(b.currency) OR abs(s.gst - b.gst) > amount_tol(b.currency)
   OR abs(s.clearing + b.gross) > amount_tol(b.currency)
   OR abs(s.clearing_functional + b.functional) > amount_tol('INR')
   OR s.gst_rate <> s.mdr_rate OR s.gst_snapshot IS DISTINCT FROM s.mdr_snapshot
   OR s.mdr_functional <> money(s.mdr * s.mdr_rate, 'INR')
   OR s.gst_functional <> money(s.gst * s.gst_rate, 'INR')
   OR s.residual_account <> CASE WHEN b.currency = 'INR' THEN '1999' ELSE '7100' END
   OR (b.currency = 'INR' AND (s.mdr_rate <> 1 OR s.mdr_snapshot IS NOT NULL))
   OR (b.currency <> 'INR' AND s.mdr_rate IS DISTINCT FROM f.mid_rate);

INSERT INTO findings  -- D5 orphan settlement journals
SELECT 'D5', 20, 'BATCH:' || s.batch_id, 'BATCH', 'UNEXPLAINED_BREAK',
       'unexplained_amount_delta', NULL, min(s.posting_date), sum(s.bank_amount), 'INR', NULL, NULL
FROM settlement_journal s WHERE s.batch_id NOT IN (SELECT batch_id FROM batch)
GROUP BY s.batch_id;

-- 6.8 E1: unbatched refunds that no C5 delta explains.
INSERT INTO findings
SELECT 'E1', 21, 'TXN:' || u.txn_id, 'TXN', 'UNEXPLAINED_BREAK', 'unexplained_amount_delta',
       NULL, u.business_date, u.gross, u.currency, NULL, NULL
FROM unbatched u WHERE u.txn_id NOT IN (SELECT refund_id FROM attribution);
```

```sql
-- 6.9 Breaks: one per key; C-2 precedence, then check order; every finding kept;
--     refs = the key's footprint.
CREATE TABLE ranked AS
SELECT *, list_position(['DUPLICATE_POSTING', 'MISSING_LEG', 'TIMING_DIFFERENCE',
                         'FX_VARIANCE', 'FEE_OR_TAX_VARIANCE', 'AMOUNT_MISMATCH',
                         'UNEXPLAINED_BREAK'], category) AS category_rank
FROM findings;

CREATE TABLE breaks AS
WITH winner AS (
  SELECT * FROM ranked
  QUALIFY row_number() OVER (PARTITION BY break_key ORDER BY category_rank, check_order) = 1)
SELECT w.break_key, w.key_kind, w.category, w.subtype, w.batch_id,
       (SELECT min(r.valid_date) FROM ranked r WHERE r.break_key = w.break_key) AS valid_date,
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
       w.delta_amount, w.delta_currency, w.delta_days, w.fx_snapshot_id,
       (SELECT list(struct_pack(check_id := r.finding, category := r.category,
                                subtype := r.subtype, delta_amount := r.delta_amount,
                                delta_currency := r.delta_currency,
                                delta_days := r.delta_days, fx_snapshot_id := r.fx_snapshot_id)
                    ORDER BY r.category_rank, r.check_order)
        FROM ranked r WHERE r.break_key = w.break_key) AS contributing_findings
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
4. **Keep only the winning finding.** Rejected at the A4 checkpoint: a break whose winner
   explains it only in part (a duplicate line on a lagged batch) would hide the rest from
   investigators and auditors. `contributing_findings` keeps all of them.
5. **Compare only when a key has exactly one bank line or journal.** The first draft did
   this. Rejected at the A4 checkpoint: a duplicate then masked every other discrepancy of
   the original, so the duplicated, lagged batch reported no lag at all. The primary-record
   rule compares the lowest reference instead.
6. **Total rules with fallbacks into UNEXPLAINED_BREAK, keyed footprints, C-2 winner, all
   findings kept.** Chosen.

## Consequences

- The oracle, the generator and the L03 matcher share one definition. Changing a rule
  changes this ADR, the oracle and the generator together. The golden set records the ADR
  version through its source run.
- `unexplained_amount_delta`, `missing_gl_leg` and `duplicate_gl_posting` double as the
  fallback sub-types of their categories (A3–A5, B3, C5–C7, D1, D2, D4, D5, E1). The
  generator injects them only in the form of section 5. `SUBTYPE_KEY_KIND` in
  `ledgerproof.core.taxonomy` therefore states the *injected* key kind; a fallback can
  carry the other one.
- `fx_tolerance_bps` is checked exactly, without rounding, so "exactly 25 bps" is clean
  by definition.
- The statutory GST rate is part of this ADR, not of the tolerances config. If the tax law
  changes, this ADR gets a new version.
- A discrepancy that exists only on a *later* duplicate (a second bank line with another
  date, say) is not compared; the break still surfaces as DUPLICATE_POSTING with the
  duplicate in its refs.
- The manifest (plan section 5.3) gains `contributing_findings`, and verification compares
  it like every other field.
- The SQL was executed with DuckDB 2.0.1. On clean generated datasets it finds nothing:
  seed 42 at 20,000 and 100,000 rows with the default config, and seed 42 at 100,000 rows
  with an even currency mix. That last dataset was also perturbed by hand, by a harness
  that computes every expected finding and delta itself:
  - each of the 12 injections of section 5 alone, a planted bank amount change (C5 + D4,
    A10) and an unattributed unbatched refund (E1);
  - each of the 25 collision pairs of section 4.5;
  - all 39 cases together, on disjoint targets.

  Every run gave exactly the expected breaks and nothing else: key, category, sub-type,
  winning delta and every contributing finding with its delta. Restoring the first draft's
  "exactly one" gating fails collision pairs 4, 9, 17, 21 and 25 (the duplicate hides the
  other finding), and pair 21's refund then surfaces as a separate E1 break. The
  amended SQL is also run against the independent oracle by a differential test (Task
  11). L00 uses DuckDB only as a dev dependency for that test; L03 adopts the script with
  its own pinned version.

## Amendments

- **2026-12-14, A4 checkpoint (owner conditions 1 and 3).** Every break keeps all its
  findings as `contributing_findings` (4.1, G5, SQL 6.9). Comparing checks use the primary
  record instead of requiring exactly one (section 3, options 4 and 5). Collision matrix
  (4.5). Rounding is stated once (3.1); tolerances, the GST band and rounding are per
  currency (3.2, SQL 6.1). D4's class is stated, and D4 also checks the currency of lines
  2–4 and the residual account (section 3). Account 1999 is `ASSET` (section 3). Contract
  violations are listed in full (section 2). An orphan `BATCH` key's `valid_date` is the
  earliest of all its dates (4.3, SQL 6.9).
- **2026-12-17, independent authors (owner condition 2).** The oracle author and the author
  of the hand-written casebook read this ADR without section 6 and listed every open
  reading instead of choosing one. Both derived all 25 rows of section 4.5 and found no
  difference. Their questions, and the answers now in the text:
  - *Semantics changed.* A credit at a bank that is not the merchant's raised nothing: new
    check C7. A4 and D4 compared functional amounts exactly, so any difference that the
    amount tolerance accepts in A3 or D4 came back as A4 or D4: A4 now uses the line's own
    amount, and D4's `1200` functional amount gets the tolerance. D3 applied the batch
    currency's mid to lines in another currency: it now needs them in the batch currency. A5
    added amounts of different currencies: its delta is now null when they differ.
  - *Semantics stated.* Section 2 is a closed list with an error-or-break rule, window
    completeness and eager lookups. Orphan keys never raise A2, C2 or D2 and have a null
    `batch_id`. The break's `delta_days` and `fx_snapshot_id` are the winner's. D4 sums F(t)
    over gateway rows. `5100` and `1300` on different snapshots are D4.
  - *Contract clarified, formats unchanged.* `ledger-files.v1` now says that the expected
    settlement date is T+`settlement_cycle_bd`, that a `:61:` value date is its statement's
    date, that the settlement clearing line sums gateway rows, and that readers check the
    contract as section 2 lists.
- **2026-12-17, accepted.** Owner conditions 1–3 are met:
  - Every collision row in section 4.5 is pinned by a test of its C-2 winner and of every
    losing finding.
  - The section 6 SQL and the independent oracle agree on generator seeds 1–20 and on all
    135 hand-written casebook cases (`test_oracle_differential.py`).
  - Section 6 and the oracle both equal the casebook's hand-worked breaks, and both equal
    the generator's manifest (seed 42 at 100,000 rows: 500 of 500).
