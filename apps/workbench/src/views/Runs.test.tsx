// @vitest-environment jsdom
import { cleanup, fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { RunDetail, RunIntegrity } from "../api/types";
import * as data from "../test/data";
import { fail, fakeClient, ok, renderWith } from "../test/fakeApi";
import { ComposeRun, RunDetailView, RunsList } from "./Runs";

afterEach(cleanup);

function detail(): RunDetail {
  return {
    run_id: data.RUN,
    dataset_dir: `out/chaos/${data.RUN}`,
    record: data.identity(),
    summary: {
      break_events: 30,
      batches_broken: 3,
      batches_total: 40,
      broken_batch_fraction: "0.075",
      event_rate: "0.012",
      gateway_rows: 2500,
      gateway_rows_touched: 40,
      rows_touched_rate: "0.016",
      per_subtype: { gst_rounding: 8 },
    },
    effective_configs: [],
    file_counts: { ledgers: 10 },
    files_total: 10,
    golden_source_dataset_sha256: "1".repeat(64),
    is_golden_source: true,
    verification_note: "Quoted from STATUS.md; the API never runs lp-verify.",
    verifier: null,
  };
}

function integrity(): RunIntegrity {
  return {
    run_id: data.RUN,
    scope: "File integrity only: this does not rerun lp-verify and proves nothing about reconciliation correctness.",
    intact: false,
    elapsed_ms: 42,
    files_recorded: 10,
    files_present: 10,
    files_matching: 9,
    mismatched_total: 1,
    mismatched: [{ path: "ledgers/gateway/2026-01-01.csv", stored: "a".repeat(64), computed: "b".repeat(64) }],
    missing_total: 0,
    missing: [],
    extra_total: 0,
    extra: [],
    links_total: 0,
    links: [],
    list_cap: 50,
    tree_hashes: [{ name: "dataset_sha256", stored: "1".repeat(64), computed: "4".repeat(64), matches: false }],
  };
}

describe("Dataset runs", () => {
  it("with no runs gives the exact create command (W2)", async () => {
    const { client } = fakeClient({ "/runs": ok(data.runs(false)) });
    renderWith(client, <RunsList />);
    expect(await screen.findByText("No dataset has been generated yet")).toBeTruthy();
    expect(screen.getByText(data.CREATE)).toBeTruthy();
  });

  it("shows artifact_unavailable with the API's command and a working Retry", async () => {
    const { client, calls } = fakeClient({
      [`/runs/${data.RUN}`]: [fail(404, "artifact_unavailable", "No run record for seed-1-rows-2500.", data.CREATE), ok(detail())],
    });
    renderWith(client, <RunDetailView runId={data.RUN} tab="identity" />);
    expect(await screen.findByText("Not available yet")).toBeTruthy();
    expect(screen.getByText("No run record for seed-1-rows-2500.")).toBeTruthy();
    expect(screen.getByText(data.CREATE)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("run.json")).toBeTruthy();
    expect(calls).toHaveLength(2);
  });

  it("never claims verification when STATUS records none for the run", async () => {
    const { client } = fakeClient({ [`/runs/${data.RUN}`]: ok(detail()) });
    renderWith(client, <RunDetailView runId={data.RUN} tab="identity" />);
    expect(await screen.findByText("No recorded verifier result for this dataset")).toBeTruthy();
  });

  it("runs integrity only on request and keeps computed and stored hashes apart", async () => {
    const { client, calls } = fakeClient({ [`/runs/${data.RUN}`]: ok(detail()), [`/runs/${data.RUN}/integrity`]: ok(integrity()) });
    renderWith(client, <RunDetailView runId={data.RUN} tab="integrity" />);
    const button = await screen.findByRole("button", { name: "Run integrity check" });
    expect(screen.getByText(/does/)).toBeTruthy();
    expect(calls).not.toContain(`/runs/${data.RUN}/integrity`);
    fireEvent.click(button);
    expect(await screen.findByText("Files do not match run.json")).toBeTruthy();
    expect(screen.getByRole("columnheader", { name: "Computed (now)" })).toBeTruthy();
    expect(screen.getByRole("columnheader", { name: "Stored (run.json)" })).toBeTruthy();
    expect(screen.getByText("ledgers/gateway/2026-01-01.csv")).toBeTruthy();
  });

  it("composes a copyable command and says it cannot run it", () => {
    const { client } = fakeClient({});
    renderWith(client, <ComposeRun />);
    expect(screen.getByText("Nothing runs from this page")).toBeTruthy();
    expect(screen.getByText("uv run lp-chaos generate --seed 42 --rows 100000")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Copy generate command" })).toBeTruthy();
  });
});
