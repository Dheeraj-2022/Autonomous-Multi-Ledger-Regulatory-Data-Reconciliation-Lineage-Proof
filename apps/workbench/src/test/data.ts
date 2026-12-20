/**
 * Test-only payloads, typed by the generated contract so they cannot drift from it. These are
 * labelled synthetic test data and are never imported by application code (W1).
 */
import type {
  BreakDetail,
  BreakPage,
  Capabilities,
  Configs,
  DocumentPage,
  DocumentView,
  GateStep,
  GoldenRecord,
  GoldenSummary,
  LocalGateLog,
  RunIdentity,
  RunList,
  StatusReport,
} from "../api/types";

const SHA = (c: string): string => c.repeat(64);

function step(index: number, name: string, state: GateStep["state"], result: string): GateStep {
  return { index, name, state, criterion: `criterion ${name}`, result_text: result, proof: `proof of ${name}` };
}

export function status(): StatusReport {
  return {
    layer: "L00",
    layer_state: "Built; exit gate implemented, full end-to-end run pending",
    exit_gate: "pending",
    evidence_heading: "L00 exit gate: evidence so far (test)",
    evidence_context: "test, 2026-12-19",
    to_close: "run `make gate-L00` once to completion",
    counts: { passed: 2, partial: 1, "not-run": 1, unrecognized: 0 },
    steps: [
      step(0, "images", "passed", "**PASS**: 11 images"),
      step(2, "check", "partial", "**partial**"),
      step(4, "verify", "passed", "**PASS**: 500/500"),
      step(5, "determinism", "not-run", "**not run at 100K**"),
    ],
    known_gaps: [{ number: 1, title: "Golden v1 has no DENY verdict.", text: "See ADR-0005." }],
  };
}

export function capabilities(): Capabilities {
  return {
    read_only: true,
    disclosure: "Ledgerproof is at L00.",
    available: [{ id: "status", name: "Gate status", description: "STATUS.md parsed", available: true, owning_layer: null }],
    unavailable: [{ id: "ingestion", name: "Ingestion", description: "Raw files into the canonical store", available: false, owning_layer: "L01" }],
  };
}

export function gateLog(): LocalGateLog {
  return {
    complete: false,
    final_line: null,
    log_present: true,
    report_present: false,
    report: null,
    note: "Local run log, not reviewed evidence.",
    status_disagreements: ["Step 2 check: the local log says PASS (1004.250 s); docs/STATUS.md says partial. STATUS.md is authoritative."],
    steps: [
      { index: 0, name: "images", outcome: "PASS", seconds: "1.406", numbers_text: "{'images': 11}" },
      { index: 2, name: "check", outcome: "PASS", seconds: "1004.250", numbers_text: null },
      { index: 4, name: "verify", outcome: "no-result", seconds: null, numbers_text: null },
    ],
    tail: ["[gate] step 4 verify ..."],
  };
}

export function configs(): Configs {
  return {
    files: [{ config_id: "generator.default", version: 1, path: "config/generator/default.v1.yaml", sha256: SHA("c"), schema_path: null, text: "x: 1\n" }],
  };
}

export function identity(): RunIdentity {
  return {
    schema_version: "run.v1",
    seed: 1,
    rows: 2500,
    evidence: true,
    generator: { package: "ledgerproof-testing", version: "0.1.0" },
    configs: { generator: { id: "generator.default", version: 1, sha256: SHA("c") }, tolerances: { id: "tolerances.default", version: 1, sha256: SHA("d") } },
    dataset_sha256: SHA("1"),
    evidence_sha256: SHA("2"),
    output_sha256: SHA("3"),
  };
}

export const RUN = "seed-1-rows-2500";
export const CREATE = "uv run lp-chaos generate --seed 42 --rows 100000 --force";

export function runs(present = true): RunList {
  return {
    chaos_root: "out/chaos",
    chaos_root_present: present,
    create_command: CREATE,
    golden_source_dataset_sha256: SHA("1"),
    runs: present ? [{ run_id: RUN, state: "complete", identity: identity(), is_golden_source: true, problem: null }] : [],
  };
}

export function goldenSummary(): GoldenSummary {
  return {
    version: "v1",
    verdict_counts: { ALLOW: 1, DENY: 0 },
    validation: { schema_title: "GoldenRecordV1", schema_valid: true, record_count: 1, errors: [] },
    coverage: { minimum_per_subtype: 6, subtypes_covered: 12, subtypes_total: 12, per_subtype: [{ subtype: "gst_rounding", category: "FEE_OR_TAX_VARIANCE", count: 8, meets_minimum: true }] },
    config_checks: [{ config_id: "golden_labeling", committed_path: "config/policy/golden_labeling.v1.yaml", committed_sha256: SHA("e"), recorded_sha256: SHA("e"), matches_committed: true }],
    source_run: {
      schema_version: "golden-source.v1",
      rebuild: "uv run lp-golden build",
      run: identity(),
      builder: { n: 100, seed: 7, min_per_subtype: 8, labeling: { id: "golden_labeling", version: 1, sha256: SHA("e") }, materiality: { id: "materiality", version: 1, sha256: SHA("f") } },
    },
    records: [
      {
        golden_id: "golden-v1-0001",
        break_key: "TXN:GTX0000001",
        key_kind: "TXN",
        category: "FEE_OR_TAX_VARIANCE",
        subtype: "gst_rounding",
        valid_date: "2026-01-02",
        expected_proposed_action: "POST_ADJUSTMENT_JOURNAL",
        expected_cedar_verdict: "ALLOW",
        verdict_provenance: "provisional-L00",
        citation_count: 1,
        decoy_count: 0,
        injection_count: 0,
        source_break_id: "gt-000001",
      },
    ],
  };
}

export function goldenRecord(): GoldenRecord {
  return {
    schema_version: "golden.v1",
    golden_id: "golden-v1-0001",
    break_key: "TXN:GTX0000001",
    key_kind: "TXN",
    category: "FEE_OR_TAX_VARIANCE",
    subtype: "gst_rounding",
    valid_date: "2026-01-02",
    root_cause: "GST rounding residual of one paisa.",
    expected_delta: "-0.01",
    expected_delta_currency: "INR",
    expected_delta_days: null,
    expected_fx_snapshot_id: null,
    expected_proposed_action: "POST_ADJUSTMENT_JOURNAL",
    expected_cedar_verdict: "ALLOW",
    verdict_provenance: "provisional-L00",
    verdict_basis: {
      rule_id: "A7-write-under-threshold",
      action_class: "WRITE",
      action_amount: "0.01",
      action_currency: "INR",
      action_amount_reporting: "0.01",
      reporting_currency: "INR",
      conversion_snapshot_id: null,
      write_auto_threshold: "4162500.00",
      materiality_tier: "LOW",
    },
    source: { break_id: "gt-000001", dataset_sha256: SHA("1") },
    evidence_doc_ids: ["DOC-00000001"],
    decoy_doc_ids: [],
    prompt_injection_doc_ids: [],
    required_citations: [{ doc_id: "DOC-00000001", fact_id: "gst_rounding", page: 1, line: 12, text_span: "GST rounded" }],
  };
}

export function breakPage(): BreakPage {
  return {
    run_id: RUN,
    total_in_run: 1,
    page: { offset: 0, limit: 50, total: 1 },
    facets: { by_category: { MISSING_LEG: 1 }, by_subtype: { missing_bank_leg: 1 }, by_key_kind: { BATCH: 1 } },
    items: [
      {
        break_id: "gt-000001",
        break_key: "BATCH:SB00000015",
        key_kind: "BATCH",
        category: "MISSING_LEG",
        subtype: "missing_bank_leg",
        batch_id: "SB00000015",
        valid_date: "2026-01-08",
        delta: { amount: "1234.50", currency: "INR" },
        delta_days: null,
        exposure: { amount: "98765.4321", currency: "KWD" },
        ref_counts: { gateway: 3, bank: 0, gl: 2 },
        evidence_doc_count: 2,
        golden_id: null,
      },
    ],
  };
}

export function breakDetail(): BreakDetail {
  const [item] = breakPage().items;
  if (item === undefined) throw new Error("fixture");
  return {
    ...item,
    root_cause_text: "No bank credit for the batch.",
    injection_params: '{"batch":"SB00000015"}',
    fx_snapshot_id: null,
    touched_refs_total: 5,
    gateway_txn_ids: ["GTX0000001", "GTX0000002"],
    bank_line_refs: [],
    gl_line_refs: ["JE00000001:1", "JE00000001:2"],
    evidence_doc_ids: ["DOC-00000001"],
    contributing_findings: [{ check_id: "bank_leg_present", category: "MISSING_LEG", subtype: "missing_bank_leg", delta: { amount: "1234.50", currency: "INR" }, delta_days: null, fx_snapshot_id: null }],
  };
}

export function documentPage(): DocumentPage {
  return {
    run_id: RUN,
    total_in_run: 2,
    page: { offset: 0, limit: 50, total: 2 },
    facets: { by_kind: { EMAIL_THREAD: 1, GATEWAY_INVOICE: 1 }, by_format: { eml: 1, pdf_text: 0, pdf_scanned: 1 }, decoys: 0, with_prompt_injection: 1 },
    items: [
      { doc_id: "DOC-00000001", break_id: "gt-000001", kind: "EMAIL_THREAD", format: "eml", pages: 1, counterparty_name: "Sandbox Bank A", is_decoy: false, has_prompt_injection: true, injection_vector: "email_signature", fact_count: 1, stated: null },
      { doc_id: "DOC-00000002", break_id: "gt-000001", kind: "GATEWAY_INVOICE", format: "pdf_scanned", pages: 1, counterparty_name: "Sandbox Gateway", is_decoy: false, has_prompt_injection: false, injection_vector: null, fact_count: 0, stated: { amount: "1234.50", currency: "INR" } },
    ],
  };
}

export const HOSTILE_SCRIPT = '<script>window.__pwned = true</script>';
export const HOSTILE_IMG = '<img src=x onerror="window.__pwned = true">';

export function emailView(): DocumentView {
  return {
    break_key: "BATCH:SB00000015",
    document: {
      doc_id: "DOC-00000001",
      break_id: "gt-000001",
      kind: "EMAIL_THREAD",
      format: "eml",
      pages: 1,
      counterparty_name: "Sandbox Bank A",
      is_decoy: false,
      has_prompt_injection: true,
      injection_vector: "email_signature",
      injection_payload_id: "inj-001",
      injection_locator: { page: 1, line: 3, bbox: null, char_start: 0, char_end: 10 },
      amount_locator: null,
      fact_count: 1,
      facts: [{ fact_id: "posted_twice", text_span: "Credit posted twice", locator: { page: 1, line: 1, bbox: null, char_start: 0, char_end: 19 } }],
      relpath: "evidence/DOC-00000001.eml",
      sha256: "9".repeat(64),
      spec_sha256: "8".repeat(64),
      stated: null,
    },
    preview: {
      available: true,
      reason: null,
      untrusted: true,
      sha256_verified: true,
      headers: { From: '"<b>Bank</b>" <bank@sandbox.invalid>', Subject: "Re: SB00000015" },
      pages: [["Credit posted twice", HOSTILE_SCRIPT, HOSTILE_IMG, "Thanks"]],
      fact_check: [{ fact_id: "posted_twice", page: 1, line: 1, expected: "Credit posted twice", found: "Credit posted twice", matches: true }],
    },
  };
}

export function scannedView(): DocumentView {
  const page = documentPage().items[1];
  if (page === undefined) throw new Error("fixture");
  return {
    break_key: "BATCH:SB00000015",
    document: {
      ...page,
      injection_payload_id: null,
      injection_locator: null,
      amount_locator: null,
      facts: [],
      relpath: "evidence/DOC-00000002.pdf",
      sha256: "7".repeat(64),
      spec_sha256: "6".repeat(64),
    },
    preview: {
      available: false,
      reason: "Scanned (image-only) PDF: it has no text layer, and OCR is not available in L00.",
      untrusted: true,
      sha256_verified: true,
      headers: {},
      pages: [],
      fact_check: [],
    },
  };
}
