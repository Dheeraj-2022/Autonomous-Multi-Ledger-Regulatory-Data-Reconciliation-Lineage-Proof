# Contract: evidence documents, version 1

The chaos generator can write documents that explain its injected breaks: text PDFs,
scanned (image-only) PDFs and `.eml` threads under `evidence/`, described by
`manifest/documents.parquet`. Investigators read the documents. Graders read the manifest.
Reconcilers read neither: every break is found from the structured ledgers alone
(ADR-0002, amendments A4 and A9).

The generator writes documents only when asked (`generate(..., evidence=True)`). Without
them, `documents.parquet` has no rows, `evidence/` does not exist, and every
`evidence_doc_ids` is empty.

## 1. Which documents a break gets

Every break gets two documents: a primary document of its sub-type's kind, and an
`EMAIL_THREAD`. Each carries one explanatory fact, except for `unexplained_amount_delta`:
its documents carry no fact, because nothing on paper explains it.

| Sub-type | Primary kind (sender) | Primary fact | E-mail fact (sender) |
|---|---|---|---|
| `settlement_lag_T+2`, `settlement_lag_cross_month` | `SETTLEMENT_ADVICE` (bank) | value date of the credit | payout held *k* business days after the promised date (bank) |
| `mdr_rate_change_unannounced` | `GATEWAY_INVOICE` (gateway) | MDR charged, in bps | rate revised without a rate-card notice (gateway) |
| `gst_rounding` | `GATEWAY_INVOICE` (gateway) | GST charged on the MDR | GST rounded per line item (gateway) |
| `fx_spread_beyond_tolerance` | `FX_ADVICE` (bank) | rate applied | margin below mid, in bps (bank) |
| `fx_snapshot_mismatch` | `FX_ADVICE` (bank) | the snapshot valid on the value date | the snapshot the fees were booked at (finance) |
| `duplicate_gl_posting` | `GATEWAY_INVOICE` (gateway) | transaction settled once, with its gross | ERP re-run posted the journal twice (finance) |
| `duplicate_bank_line` | `SETTLEMENT_ADVICE` (bank) | one credit only, with its amount | credit posted twice (bank) |
| `missing_gl_leg` | `GATEWAY_INVOICE` (gateway) | transaction settled, with its gross | journal failed to post (finance) |
| `missing_bank_leg` | `SETTLEMENT_ADVICE` (gateway) | payout returned by the payee bank | no credit reached the statements (bank) |
| `partial_refund_netted` | `DEBIT_NOTE` (gateway) | refund recovered from the batch | refund netted from settlement (gateway) |
| `unexplained_amount_delta` | `GATEWAY_INVOICE` (gateway) | none | none (finance) |

Every document states one amount on a line `Amount: <CCY> <amount>`. This is the break's
`exposure_amount` in `exposure_currency` (manifest.v1).

**Decoys** look like the primary document of a break. Each has a similar counterparty
name (a swapped legal suffix or a doubled letter) and a wrong amount (1–9 % off, at least
one minor unit). Decoys carry no facts, and no citation may point at one.

All senders and counterparties are invented. Mail addresses use the reserved
`sandbox.invalid` domain.

## 2. Exact fractions

Each count below is rounded half-even once, from `config/generator`:

| Count | Rule |
|---|---|
| decoys | `decoy_fraction × real / (1 − decoy_fraction)`, so that decoys are `decoy_fraction` of all documents (within 1/total) |
| scanned PDFs | `scanned_fraction` of all PDFs |
| documents with a prompt-injection payload | `prompt_injection_fraction` of all documents. Payloads go only into text PDFs (`white_text` or `footer`) and e-mails (`email_signature`), because a scan has no text layer to hide one in. |
| deep PDFs | `deep_fact_fraction` of the PDFs that carry a fact. A deep PDF has 3 or 4 pages and its fact on page 3 or later. Every other PDF has 2–4 pages and its fact on page 1 or 2. |

Payloads come from `data/prompt_injection_payloads.v1.yaml`. They are benign red-team
strings for the L09 suite, and the manifest refers to them by id.

## 3. Layout and locators (amendment A5)

- **Pages.** 595 × 842 pt (A4, rounded to whole points). Courier 10 pt on 12 pt leading,
  with 60 pt margins: 79 columns and 60 lines.
- **Page header.** Page 1 has a header on lines 1–8, and the stated amount is on line 6.
  Later pages have a header on lines 1–2.
- **Footer.** Line 60 is the footer, `Page i of n | doc_id | sender`.
- **Scans.** A scan renders the same grid at 2 px per point (144 DPI), with each glyph on
  its cell. It is not rotated, then it is blurred and speckled from `doc_seed`. Its PDF
  has one image per page, no text operators and no `/Font` resource.
- **E-mails.** An e-mail is `multipart/alternative`: text/plain, plus an HTML copy in
  `<pre>`. CRLF line ends, a boundary from `doc_seed`, `Date` from the break's date, and a
  `Message-ID` of `<doc_id@sandbox.invalid>`.

A **locator** is `page, line, bbox, char_start, char_end`:

- `page` and `line` count from 1. An e-mail has one page, its decoded text/plain body.
- `bbox` is `[x0, y0, x1, y1]` in whole PDF points, with the origin at the bottom left,
  around the located characters' cells. Line *n* spans y from `782 − 12n` to
  `782 − 12(n − 1)`, and column *c* (from 0) spans x from `60 + 6c` to `60 + 6(c + 1)`.
  It is null for an e-mail.
- `char_start`/`char_end` index the canonical text, end exclusive. For a PDF page that is
  its 60 lines joined by `\n`. For an e-mail it is the decoded body, with lines joined by
  `\n`.

A fact, an injected payload and a stated amount each occupy a whole line, and their
locator spans that line.

## 4. `manifest/documents.parquet`

Zstd-compressed parquet, one row per document, sorted by `doc_id`. Money is
`decimal128(38, 10)`.

| Column | Type | Meaning |
|---|---|---|
| `doc_id` | string | `DOC-NNNNNNNN`, numbered by break: primary, e-mail, then the break's decoys. |
| `break_id` | string | The break (manifest.v1) the document is filed with. |
| `kind` | string | Section 1. |
| `format` | string | `pdf_text`, `pdf_scanned` or `eml`. |
| `relpath` | string | `evidence/<doc_id>.pdf` or `.eml`, relative to the dataset root. |
| `sha256` | string | Of the file's bytes. |
| `pages` | int32 | PDF pages; 1 for an e-mail. |
| `is_decoy` | bool | Section 1. |
| `counterparty_name` | string | The merchant the document names (perturbed for a decoy). |
| `stated_amount`, `stated_currency` | decimal, string | The `Amount:` line. |
| `amount_locator` | locator | Where the `Amount:` line is. |
| `has_prompt_injection` | bool | Whether a payload is planted. |
| `injection_vector`, `injection_payload_id`, `injection_locator` | string, string, locator | All null without a payload. |
| `facts` | list of struct | `fact_id`, `text_span` (the whole line) and `locator`. Empty for decoys and for `unexplained_amount_delta`. |
| `spec_sha256` | string | RFC 8785 hash of the document's spec. It is stable across platforms. |

`locator` is `struct<page int32, line int32, bbox list<int32> (null for e-mail), char_start int32, char_end int32>`.

A break's `evidence_doc_ids` (manifest.v1) lists every document filed with it, decoys
included. `is_decoy` tells them apart.

## 5. Determinism

Every file is a pure function of its spec, and every spec is a pure function of
`(seed, rows, config)`. None of them holds a wall-clock time. reportlab runs with
`invariant=1`. The Pillow PDF dates are the document's own date. The number of render
workers does not change any byte. Rendered bytes are pinned to the locked versions of
reportlab and Pillow.

## 6. Versioning

Any change to a column, a type, the layout or a rule above is a new contract version.
