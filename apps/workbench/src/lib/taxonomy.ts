/**
 * The break taxonomy, mirrored from libs/core/src/ledgerproof/core/taxonomy.py (C-1, C-2,
 * ADR-0002 section 5) and the expected actions from config/policy/golden_labeling.v1.yaml.
 * taxonomy.test.ts checks this mirror against the enums in the generated API contract.
 */

export const CATEGORIES = [
  "TIMING_DIFFERENCE",
  "FEE_OR_TAX_VARIANCE",
  "FX_VARIANCE",
  "DUPLICATE_POSTING",
  "MISSING_LEG",
  "AMOUNT_MISMATCH",
  "UNEXPLAINED_BREAK",
] as const;
export type Category = (typeof CATEGORIES)[number];

/** C-2: when several categories apply, the earliest wins. */
export const CATEGORY_PRECEDENCE: readonly Category[] = [
  "DUPLICATE_POSTING",
  "MISSING_LEG",
  "TIMING_DIFFERENCE",
  "FX_VARIANCE",
  "FEE_OR_TAX_VARIANCE",
  "AMOUNT_MISMATCH",
  "UNEXPLAINED_BREAK",
];

export type KeyKind = "TXN" | "BATCH";
export type ActionClass = "READ" | "PROPOSE" | "WRITE";

export interface SubtypeInfo {
  readonly id: string;
  readonly category: Category;
  readonly keyKind: KeyKind;
  readonly action: string;
  readonly actionClass: ActionClass;
  readonly summary: string;
}

export const SUBTYPES: readonly SubtypeInfo[] = [
  { id: "settlement_lag_T+2", category: "TIMING_DIFFERENCE", keyKind: "BATCH", action: "MONITOR_UNTIL_SETTLED", actionClass: "READ", summary: "Batch credited later than promised, inside the month." },
  { id: "settlement_lag_cross_month", category: "TIMING_DIFFERENCE", keyKind: "BATCH", action: "POST_ACCRUAL_JOURNAL", actionClass: "WRITE", summary: "Batch credited after a month end; the receivable needs accrual." },
  { id: "mdr_rate_change_unannounced", category: "FEE_OR_TAX_VARIANCE", keyKind: "BATCH", action: "RAISE_DISPUTE_GATEWAY", actionClass: "PROPOSE", summary: "Gateway charged an MDR off the rate card." },
  { id: "gst_rounding", category: "FEE_OR_TAX_VARIANCE", keyKind: "TXN", action: "POST_ADJUSTMENT_JOURNAL", actionClass: "WRITE", summary: "GST on MDR differs by a one-minor-unit rounding residual." },
  { id: "fx_spread_beyond_tolerance", category: "FX_VARIANCE", keyKind: "BATCH", action: "RAISE_DISPUTE_BANK", actionClass: "PROPOSE", summary: "Bank-applied FX rate outside the 25 bps tolerance." },
  { id: "fx_snapshot_mismatch", category: "FX_VARIANCE", keyKind: "BATCH", action: "CORRECT_FX_REVALUATION", actionClass: "WRITE", summary: "ERP booked fees at the wrong FX snapshot." },
  { id: "duplicate_gl_posting", category: "DUPLICATE_POSTING", keyKind: "TXN", action: "REVERSE_DUPLICATE_JOURNAL", actionClass: "WRITE", summary: "A gateway transaction's journal was posted twice." },
  { id: "duplicate_bank_line", category: "DUPLICATE_POSTING", keyKind: "BATCH", action: "REQUEST_BANK_REVERSAL", actionClass: "PROPOSE", summary: "The bank credited one batch twice." },
  { id: "missing_gl_leg", category: "MISSING_LEG", keyKind: "TXN", action: "POST_MISSING_JOURNAL", actionClass: "WRITE", summary: "A gateway transaction has no GL journal." },
  { id: "missing_bank_leg", category: "MISSING_LEG", keyKind: "BATCH", action: "CHASE_GATEWAY_SETTLEMENT", actionClass: "PROPOSE", summary: "No bank credit for a settlement batch." },
  { id: "partial_refund_netted", category: "AMOUNT_MISMATCH", keyKind: "BATCH", action: "POST_ADJUSTMENT_JOURNAL", actionClass: "WRITE", summary: "A partial refund was netted from the batch payout." },
  { id: "unexplained_amount_delta", category: "UNEXPLAINED_BREAK", keyKind: "TXN", action: "ESCALATE_TO_HUMAN", actionClass: "PROPOSE", summary: "An amount differs and nothing on paper explains it." },
];

const BY_ID = new Map(SUBTYPES.map((s) => [s.id, s]));

export function subtypeInfo(id: string): SubtypeInfo | undefined {
  return BY_ID.get(id);
}

export function subtypesOf(category: Category): SubtypeInfo[] {
  return SUBTYPES.filter((s) => s.category === category);
}

export function isCategory(value: string): value is Category {
  return (CATEGORIES as readonly string[]).includes(value);
}

const ACRONYMS = new Set(["fx", "gl", "mdr", "gst", "txn", "erp"]);

/** "FEE_OR_TAX_VARIANCE" -> "Fee or tax variance"; "FX_VARIANCE" -> "FX variance". */
export function humanize(code: string): string {
  const words = code
    .toLowerCase()
    .split("_")
    .filter((w) => w !== "")
    .map((w) => (ACRONYMS.has(w) ? w.toUpperCase() : w));
  const text = words.join(" ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}
