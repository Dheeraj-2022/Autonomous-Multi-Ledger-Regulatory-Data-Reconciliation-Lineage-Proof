# services/workflows

Temporal workflows: deterministic code only; all I/O, clocks, randomness and LLM calls live in idempotent activities (I-4). Workflow code imports no service package and no I/O driver (import contract `workflows-deterministic`): activities are called by name.

**Status:** `ingest_run.IngestRunWorkflow` (Layer 01 Phase 1) runs one ledger close from pinning a cut to a sealed snapshot. Its activities are `ledgerproof.ingestion.activities`. Its tests (`tests/test_wf_ingest_run.py`) need the L01 stack and the local Temporal server.
