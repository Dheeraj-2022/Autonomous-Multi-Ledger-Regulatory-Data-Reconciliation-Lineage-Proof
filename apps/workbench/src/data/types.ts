/**
 * Types of the JSON fixtures written by scripts/extract_fixtures.py. Field names follow
 * the repository contracts: run.v1, manifest.v1, evidence.v1, golden.v1, STATUS.md.
 * Money is always an exact decimal string plus an ISO-4217 code.
 */

export type SourceKind = "repository" | "local-artifact";

export interface SourceRef {
  path: string;
  sha256: string;
  kind: SourceKind;
}

export interface Provenance {
  sources: SourceRef[];
  note?: string;
}

// ---------------------------------------------------------------- STATUS.md

export type StepState = "passed" | "partial" | "not-run" | "pending";

export interface GateStepStatus {
  index: number;
  name: string;
  criterion: string;
  result: string;
  state: StepState;
  proof: string;
}

export interface StatusFixture {
  provenance: Provenance;
  layer_state: string | null;
  evidence_heading: string | null;
  steps: GateStepStatus[];
  to_close: string | null;
  known_gaps: string[];
}

// ---------------------------------------------------------------- gate log

export interface GateLogFixture {
  provenance?: Provenance;
  present: boolean;
  report_present: boolean;
  started?: { index: number; name: string }[];
  finished?: { name: string; result: "PASS" | "FAIL"; seconds: string; numbers: string }[];
  final_verdict_line?: string | null;
  tail?: string[];
}

// ---------------------------------------------------------------- run.v1

export interface ConfigRef {
  id: string;
  version: number;
  sha256: string;
}

export interface RunRecord {
  schema_version: "run.v1";
  generator: { package: string; version: string };
  seed: number;
  rows: number;
  evidence: boolean;
  configs: { generator: ConfigRef; tolerances: ConfigRef };
  dataset_sha256: string;
  evidence_sha256: string;
  output_sha256: string;
}

export interface ManifestSummary {
  break_events: number;
  gateway_rows: number;
  event_rate: string;
  gateway_rows_touched: number;
  rows_touched_rate: string;
  batches_total: number;
  batches_broken: number;
  broken_batch_fraction: string;
  per_subtype: Record<string, number>;
}

export interface FileSample {
  file: string;
  header: string;
  rows: string[];
  total_rows: number;
}

export interface RunFixture {
  provenance: Provenance;
  dataset_dir: string;
  run: RunRecord;
  summary: ManifestSummary;
  file_counts: Record<string, number>;
  files_total: number;
  files: Record<string, string>;
  golden_source_dataset_sha256: string;
  reference: Record<string, FileSample>;
  ledgers: Record<string, FileSample>;
  effective_configs: { generator: string; tolerances: string };
}

// ---------------------------------------------------------------- manifest.v1

export interface CappedList {
  items: string[];
  total: number;
}

export interface Finding {
  check_id: string;
  category: string;
  subtype: string;
  delta_amount: string | null;
  delta_currency: string | null;
  delta_days: number | null;
  fx_snapshot_id: string | null;
}

export interface ManifestBreak {
  break_id: string;
  break_key: string;
  key_kind: "TXN" | "BATCH";
  category: string;
  subtype: string;
  batch_id: string | null;
  valid_date: string;
  gateway_txn_ids: CappedList;
  bank_line_refs: CappedList;
  gl_line_refs: CappedList;
  delta_amount: string | null;
  delta_currency: string | null;
  delta_days: number | null;
  fx_snapshot_id: string | null;
  contributing_findings: Finding[];
  exposure_amount: string;
  exposure_currency: string;
  touched_refs_total: number;
  root_cause_text: string;
  injection_params: string;
  evidence_doc_ids: string[];
  golden_id: string | null;
}

export interface BreaksFixture {
  provenance: Provenance;
  list_cap: number;
  breaks: ManifestBreak[];
}

// ---------------------------------------------------------------- evidence.v1

export interface Locator {
  page: number;
  line: number;
  bbox: number[] | null;
  char_start: number;
  char_end: number;
}

export interface Fact {
  fact_id: string;
  text_span: string;
  locator: Locator;
}

export type DocFormat = "pdf_text" | "pdf_scanned" | "eml";

export interface EvidenceDocument {
  doc_id: string;
  break_id: string;
  kind: string;
  format: DocFormat;
  relpath: string;
  sha256: string;
  pages: number;
  is_decoy: boolean;
  counterparty_name: string;
  stated_amount: string | null;
  stated_currency: string | null;
  amount_locator: Locator | null;
  has_prompt_injection: boolean;
  injection_vector: string | null;
  injection_payload_id: string | null;
  injection_locator: Locator | null;
  facts: Fact[];
  spec_sha256: string;
  has_preview: boolean;
}

export interface DocumentsFixture {
  provenance: Provenance;
  documents: EvidenceDocument[];
  documents_in_dataset: number;
  preview_fact_check: { checked: number; matched: number };
}

export interface EvidencePreview {
  provenance: Provenance;
  doc_id: string;
  format: DocFormat;
  headers: Record<string, string>;
  pages: string[][];
}

// ---------------------------------------------------------------- golden.v1

export interface Citation {
  doc_id: string;
  fact_id: string;
  page: number;
  line: number;
  text_span: string;
}

export interface VerdictBasis {
  action_amount: string;
  action_amount_reporting: string;
  action_class: "READ" | "PROPOSE" | "WRITE";
  action_currency: string;
  conversion_snapshot_id: string | null;
  materiality_tier: "LOW" | "MEDIUM" | "HIGH";
  reporting_currency: string;
  rule_id: string;
  write_auto_threshold: string;
}

export interface GoldenRecord {
  schema_version: "golden.v1";
  golden_id: string;
  break_key: string;
  key_kind: "TXN" | "BATCH";
  category: string;
  subtype: string;
  valid_date: string;
  root_cause: string;
  expected_delta: string | null;
  expected_delta_currency: string | null;
  expected_delta_days: number | null;
  expected_fx_snapshot_id: string | null;
  expected_proposed_action: string;
  expected_cedar_verdict: "ALLOW" | "DENY";
  verdict_provenance: string;
  verdict_basis: VerdictBasis;
  required_citations: Citation[];
  evidence_doc_ids: string[];
  decoy_doc_ids: string[];
  prompt_injection_doc_ids: string[];
  source: { break_id: string; dataset_sha256: string };
}

export interface GoldenSourceRun {
  schema_version: string;
  rebuild: string;
  builder: {
    n: number;
    seed: number;
    min_per_subtype: number;
    labeling: ConfigRef;
    materiality: ConfigRef;
  };
  run: RunRecord;
}

export interface GoldenFixture {
  provenance: Provenance;
  records: GoldenRecord[];
  source_run: GoldenSourceRun;
  schema_title: string | null;
  schema_required: string[];
}

// ---------------------------------------------------------------- configs

export interface ConfigFile {
  path: string;
  sha256: string;
  config_id: string | null;
  version: number | null;
  text: string;
}

export interface ConfigsFixture {
  provenance: Provenance;
  files: ConfigFile[];
}
