# Contract: generated ledger files, version 1

This contract defines every file the chaos generator writes under `ledgers/`, `reference/`
and `run/` in a dataset directory. Readers (the L00 oracle, and later the ingestion layer)
rely on this document only, never on the generator's code. Break semantics, meaning which
differences between these files count as a break and how they are classified, are in
[ADR-0002](../adr/0002-break-taxonomy-semantics.md).

The generator also writes `manifest/`, `evidence/` and `run.json`. They are ground truth
and documents, not ledgers, and readers of ledgers must not use them (amendment A9).

## 1. Common rules

| Topic | Rule |
|---|---|
| Encoding | UTF-8, no byte-order mark. |
| CSV | RFC 4180: a header row, then one record per line, comma-delimited. A field is quoted with `"` only when it contains a comma, a quote or a line break; an embedded quote is doubled. Line ending `\n` (LF). |
| MT940 | Line ending `\r\n` (CRLF), see section 4. |
| Empty field | Means "no value" (null). |
| Amount | Plain decimal string: optional `-`, digits, `.`, then **exactly** the currency's ISO-4217 minor-unit digits (INR, USD, EUR and AED all have 2). No thousands separators, no exponent, no `+`. Examples: `1000.00`, `-250.50`, `0.00`. |
| Rate | Plain decimal string. FX mid rates and GL `fx_rate` have exactly 6 decimals (`83.250000`). Bank-applied rates (`fx_rate_applied`, MT940 `RATE`) have exactly 10 (`83.1251250000`). |
| Basis points | Integer; 1 bp = 0.0001. |
| Date | `YYYY-MM-DD`. A *business date* is a calendar date in IST (UTC+05:30). |
| Timestamp | `YYYY-MM-DDTHH:MM:SSZ`, UTC. |
| Boolean | `true` or `false`. |
| Currency | ISO-4217 alphabetic code. Ledgers use INR, USD, EUR and AED. |
| File order | Every file's records are in the order stated for that file; readers may rely on it. |

Money is never a binary float, in files or in readers: parse amounts and rates as exact
decimals.

Three date windows (the defaults give 2026-01-01..03-31, ..04-30 and 2025-12-18..2026-05-01):

| Window | Extent | Files that cover it |
|---|---|---|
| Period | the gateway business dates | one gateway file per calendar day |
| Statement window | the period's first day to 30 days (`statement_buffer_days`) after its last day | bank statements and GL month files |
| Calendar window | 14 days before the period to one day after the statement window | `business_calendar.csv`; FX snapshots on its business days |

## 2. Gateway: `ledgers/gateway/gateway_txns_YYYY-MM-DD.csv`

One file per calendar day of the period, weekends and holidays included (card sales do
not stop); a day without transactions has a header-only file. The file name's date is the
business date of every row in it. Rows are ordered by `txn_time_utc`, then
`gateway_txn_id`.

| Column | Meaning |
|---|---|
| `gateway_txn_id` | Unique id, `GTX` + 10 digits. Unique across all gateway files. |
| `merchant_id` | `MID` + 4 digits; see `reference/merchants.csv`. |
| `merchant_name` | As in `reference/merchants.csv`. |
| `order_id` | `ORD` + 10 digits. A refund carries the order id of the sale it refunds. |
| `txn_type` | `SALE` or `REFUND`. |
| `original_txn_id` | For `REFUND`: the `gateway_txn_id` of the refunded sale. Empty for `SALE`. |
| `payment_method` | `CARD`, `NETBANKING` or `WALLET`. |
| `txn_time_utc` | When the payment happened. |
| `business_date` | `txn_time_utc` converted to IST, date part. Equals the file-name date. |
| `currency` | The transaction and settlement-batch currency. |
| `gross_amount` | Amount paid by the customer. Positive for `SALE`, negative for `REFUND`. |
| `mdr_rate_bps` | MDR rate charged on this row. `0` for `REFUND`. |
| `mdr_fee` | MDR charged on this row, in `currency`. `0.00` for `REFUND`. |
| `gst_on_mdr` | GST charged on the MDR, in `currency`. `0.00` for `REFUND`. |
| `net_amount` | `gross_amount - mdr_fee - gst_on_mdr`. |
| `settlement_batch_id` | `SB` + 8 digits: the batch this row settles in. Empty for an unbatched refund. |
| `expected_settlement_date` | The gateway's promised settlement date for the batch: `business_date` + the merchant's `settlement_cycle_bd` business days (section 3). Empty for an unbatched refund. |

How the gateway computes a row. Clean rows follow these rules exactly; which departures
count as breaks is defined in ADR-0002, not here.

- `mdr_fee = round_half_even(gross_amount × mdr_rate_bps / 10000, minor units)`, where the
  contracted `mdr_rate_bps` is the rate card's rate on the `business_date`.
- `gst_on_mdr = round_half_even(mdr_fee × gst_bps / 10000, minor units)`, with `gst_bps = 1800`
  (18 % GST on the MDR).
- All rows of one batch share `merchant_id`, `currency`, `payment_method`, `business_date`
  and `expected_settlement_date`. A batch has 50 to 2000 rows.
- A `REFUND` returns all or part of one earlier `SALE` (earlier in
  `(txn_time_utc, gateway_txn_id)` order) of the same merchant and currency, and carries its
  `order_id`. Its `gross_amount` is the negative of the refunded part. A sale is refunded at
  most once. A refund in a batch is netted in that batch's settlement.

## 3. Reference data: `reference/*.csv`

| File | Columns (in order) | Order | Meaning |
|---|---|---|---|
| `merchants.csv` | `merchant_id, merchant_name, bank, settlement_cycle_bd` | `merchant_id` | `bank` is `A_MT940` or `B_CSV`: the bank this merchant's batches settle to. `settlement_cycle_bd` is T+n in business days. |
| `rate_cards.csv` | `merchant_id, payment_method, effective_from, mdr_bps` | merchant, method, `effective_from` | The **contracted** MDR. The rate on date d is the row with the latest `effective_from <= d`. Announced mid-period changes appear as later rows. |
| `fx_snapshots.csv` | `snapshot_id, currency, valid_date, mid_rate` | currency, `valid_date` | INR per one unit of `currency`, 6 dp. One row per business day per foreign currency (USD, EUR, AED). `snapshot_id` = `FXS-YYYYMMDD-CCY`. The snapshot *valid at* date d is the row with the latest `valid_date <= d`. |
| `business_calendar.csv` | `date, is_business_day, day_type` | `date` | Every calendar day of the calendar window (section 1). `day_type` is `WEEKEND` on Saturday and Sunday, else `HOLIDAY` on a bank holiday, else `BUSINESS`; only `BUSINESS` days are business days. |
| `bank_accounts.csv` | `account_id, bank, bank_name, currency, gl_account_code, opening_balance` | `account_id` | One INR settlement account per bank. `opening_balance` is the balance before the first statement. |
| `chart_of_accounts.csv` | `account_code, account_name, account_type` | `account_code` | `account_type` is `ASSET`, `INCOME` or `EXPENSE`. |

Business-day arithmetic: "date + n business days" (n >= 1) is the n-th business day
strictly after the date; "- n" is the n-th strictly before.

## 4. Bank A: `ledgers/bank/bank_a_<account_id>_YYYY-MM.mt940`

SWIFT MT940-style statements for bank `A_MT940`'s account, one file per calendar month,
CRLF line endings. Each file holds one statement per business day of that month within
the statement window (empty statements included), in date order. A statement is:

```
:20:STM<YYYYMMDD>
:25:<account_id>
:28C:<n>/1
:60F:C<YYMMDD>INR<opening>
:61:<YYMMDD><MMDD>C<amount>NTRF<batch_id>//<bank_ref>      (0..n lines, each followed by its :86:)
:86:/SETL/<batch_id>/MID/<merchant_id>[/ORIG/<ccy> <orig_amount>/RATE/<rate>]
:62F:C<YYMMDD>INR<closing>
-
```

- `<YYYYMMDD>` and `<YYMMDD>` in `:20:`, `:60F:` and `:62F:` are the statement date.
- `:28C:` `n` counts statements from 1, continuously across files.
- Amounts in MT940 use a **comma** as decimal separator and always have 2 decimals
  (`1234,50`); balances are credit (`C`) balances.
- `:61:` value date (`YYMMDD`) is the date the funds are credited and equals the statement
  date; entry date (`MMDD`) equals the value date. `C` means credit; every line is a credit. The customer reference
  is the settlement batch id and the bank reference follows `//`.
- `:86:` `ORIG` and `RATE` appear only for a batch in a foreign currency: the batch net in
  its currency (dot decimal separator, 2 decimals) and the rate the bank applied
  (INR per unit, 10 decimals). The credited INR amount is `round_half_even(orig × rate, 2)`.
- Balances: opening of the first statement = the account's `opening_balance`. Closing =
  opening + the sum of the statement's `:61:` amounts. Each opening equals the previous
  statement's closing.

## 5. Bank B: `ledgers/bank/bank_b_<account_id>_YYYY-MM.csv`

Bank `B_CSV`'s account, one CSV per calendar month (by `booking_date`) within the
statement window (a header-only file for a month with no credits). Rows are ordered by
`booking_date`, then `bank_ref`.

| Column | Meaning |
|---|---|
| `bank_ref` | Unique bank reference, `BRB` + 11 digits. |
| `account_id` | The account. |
| `booking_date` | Date the bank booked the credit; equals `value_date`. |
| `value_date` | Date the funds are credited. |
| `direction` | `CR` (credit). |
| `currency` | `INR`. |
| `amount` | Credited INR amount (positive). |
| `settlement_ref` | The settlement batch id. |
| `merchant_id` | The batch's merchant. |
| `orig_currency` | Batch currency for a foreign batch; empty for INR. |
| `orig_amount` | Batch net in `orig_currency`; empty for INR. |
| `fx_rate_applied` | Rate the bank applied (INR per unit); empty for INR. `amount = round_half_even(orig_amount × fx_rate_applied, 2)`. |
| `narrative` | `SETTLEMENT <batch_id> <merchant_id>`. |
| `running_balance` | Account balance after this row. The first row's balance is `opening_balance` + its amount; each later row adds its amount to the previous row's balance, across month files. |

Bank A's bank references are `BRA` + 11 digits.

## 6. ERP general ledger: `ledgers/erp/gl_journal_lines_YYYY-MM.csv`

Journal lines, one CSV per calendar month (by `posting_date`) of the statement window
(header-only if empty). Lines are ordered by `posting_date`, then `journal_id`, then `line_no`. Every journal
balances: the sum of `functional_amount` over its lines is exactly `0.00`.

| Column | Meaning |
|---|---|
| `journal_id` | `JE` + 10 digits; all lines of a journal share it. |
| `line_no` | 1, 2, ... within the journal. |
| `journal_type` | `GATEWAY_TXN` or `SETTLEMENT`. |
| `posting_date` | Accounting date. |
| `account_code`, `account_name` | From `reference/chart_of_accounts.csv`. |
| `currency` | Currency of `amount`. |
| `amount` | Signed: positive = debit, negative = credit. |
| `functional_currency` | Always `INR`. |
| `functional_amount` | Signed INR amount of the line. |
| `fx_rate` | Rate used for the functional amount (INR per unit): an FX snapshot mid, or `1.000000` for INR. Empty where the functional amount is not `amount × rate` (the clearing line of a settlement journal). |
| `fx_snapshot_id` | The snapshot whose mid is `fx_rate`. Empty for INR lines and wherever `fx_rate` is empty. |
| `reference` | `gateway_txn_id` for `GATEWAY_TXN`; the settlement batch id for `SETTLEMENT`. |
| `description` | Free text. |

**`GATEWAY_TXN` journal**: one per gateway row, posted on its `business_date`, 2 lines:

| line | account | amount | functional_amount |
|---|---|---|---|
| 1 | `1200` Gateway clearing | `+gross_amount` | `+F` |
| 2 | `4000` Sales revenue | `-gross_amount` | `-F` |

`F = round_half_even(gross_amount × rate, 2)`, where `rate` is the mid of the FX snapshot
valid at `business_date` (or 1 for INR). Both lines carry that rate and snapshot id. A
refund's negative gross reverses the entries.

**`SETTLEMENT` journal**: one per credited batch, posted on the bank value date, with
`reference` = batch id:

| line | account | currency | amount | functional_amount | fx_rate / fx_snapshot_id |
|---|---|---|---|---|---|
| 1 | bank's `gl_account_code` (`1101` or `1102`) | INR | credited INR amount | same | `1.000000` / empty |
| 2 | `5100` MDR expense | batch | `+Σ mdr_fee` | `round_half_even(Σ mdr_fee × rate, 2)` | settlement rate |
| 3 | `1300` GST input credit | batch | `+Σ gst_on_mdr` | `round_half_even(Σ gst_on_mdr × rate, 2)` | settlement rate |
| 4 | `1200` Gateway clearing | batch | `-Σ gross_amount` | `-Σ F` over the batch's gateway rows (`F` as above) | empty / empty |
| 5 | `7100` FX gain/loss (foreign batch) or `1999` Suspense (INR batch) | INR | `-(sum of functional of lines 1-4)` | same | `1.000000` / empty |

The sums run over the batch's gateway rows, also when a row's own `GATEWAY_TXN` journal is
missing, duplicated or wrong. The settlement rate is the mid of a snapshot
the ERP chose; it is recorded in `fx_rate` and `fx_snapshot_id` (for INR batches,
`1.000000` and empty). Line 5 is present only when its amount is not zero.

## 7. Run configuration: `run/`

| File | Content |
|---|---|
| `run/generator.config.yaml` | The effective generator config: the loaded file with any overrides applied, written as YAML from the validated model. It validates against `config/schemas/generator.v1.schema.json`. Readers of ledgers do not need it. |
| `run/tolerances.config.yaml` | The exact reconciliation tolerances file used (byte copy), schema `config/schemas/tolerances.v1.schema.json`. ADR-0002 defines how each tolerance applies. |

## 8. Versioning

Any change to a file name, column, order, format or meaning in this document is a new
contract version (`ledger-files.v2.md`) with an ADR. Nothing in a dataset names its
contract version, so a silent change could corrupt a reader's results. Which rules of this
contract the oracle enforces at run time, and which departures are breaks instead, is
ADR-0002 section 2.
