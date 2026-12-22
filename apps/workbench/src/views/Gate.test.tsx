// @vitest-environment jsdom
import { cleanup, screen } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it } from "vitest";
import { parseRoute } from "../lib/route";
import * as data from "../test/data";
import { fakeClient, ok, renderWith } from "../test/fakeApi";
import { GateView } from "./Gate";

afterEach(cleanup);
beforeAll(() => {
  Element.prototype.scrollIntoView = (): void => undefined;
});

function gateClient(): ReturnType<typeof fakeClient> {
  return fakeClient({
    "/status": ok(data.status()),
    "/gate/local-log": ok(data.gateLog()),
    "/configs": ok(data.configs()),
    "/golden": ok(data.goldenSummary()),
    "/runs": ok(data.runs()),
  });
}

describe("Gate & audit", () => {
  it("groups STATUS steps in words and keeps the exit gate pending", async () => {
    const { client } = gateClient();
    renderWith(client, <GateView route={parseRoute("#/gate?step=2")} />);
    expect(await screen.findByText("Proven (2)")).toBeTruthy();
    expect(screen.getByText("Partial (1)")).toBeTruthy();
    expect(screen.getByText("Not run (1)")).toBeTruthy();
    expect(screen.getAllByText("Exit gate pending").length).toBeGreaterThan(0);
    expect(screen.queryByText(/exit gate: passed/i)).toBeNull();
  });

  it("quotes STATUS's layer state instead of asserting on its own whether the gate ran", async () => {
    const status = { ...data.status(), layer_state: "Built; `make gate-L00` PASS from the working copy; clean-clone run pending" };
    const { client } = fakeClient({
      "/status": ok(status),
      "/gate/local-log": ok(data.gateLog()),
      "/configs": ok(data.configs()),
      "/golden": ok(data.goldenSummary()),
      "/runs": ok(data.runs()),
    });
    renderWith(client, <GateView route={parseRoute("#/gate")} />);
    expect(await screen.findByText(/STATUS\.md records L00 as:.*clean-clone run pending/)).toBeTruthy();
    expect(screen.queryByText(/has not run to completion/)).toBeNull();
    expect(screen.getAllByText("Exit gate pending").length).toBeGreaterThan(0);
  });

  it("titles the gate callout from the API's exit_gate, never a hard-coded 'pending'", async () => {
    const status = {
      ...data.status(),
      layer_state: "Built; `make gate-L00` PASS from a clean clone; L00 exit gate closed",
      exit_gate: "unrecognized" as const,
      to_close: null,
    };
    const { client } = fakeClient({
      "/status": ok(status),
      "/gate/local-log": ok(data.gateLog()),
      "/configs": ok(data.configs()),
      "/golden": ok(data.goldenSummary()),
      "/runs": ok(data.runs()),
    });
    renderWith(client, <GateView route={parseRoute("#/gate")} />);
    expect(await screen.findByText(/^L00 exit gate: state unrecognized/)).toBeTruthy();
    expect(screen.queryByText(/^L00 exit gate: pending/)).toBeNull();
    expect(screen.getAllByText("Exit gate state unrecognized").length).toBeGreaterThan(0);
    expect(screen.queryByText(/exit gate: passed/i)).toBeNull();
  });

  it("states plainly that no audit hash chain exists in L00", async () => {
    const { client } = gateClient();
    renderWith(client, <GateView route={parseRoute("#/gate")} />);
    expect(screen.getByText("No audit hash chain exists in L00")).toBeTruthy();
    expect(await screen.findByText("Configuration provenance")).toBeTruthy();
  });

  it("shows the local log separately, with its disagreement and STATUS as the authority", async () => {
    const { client } = gateClient();
    renderWith(client, <GateView route={parseRoute("#/gate")} />);
    expect(await screen.findByText("Local gate log (not authoritative)")).toBeTruthy();
    expect(screen.getByText("This log disagrees with STATUS.md. STATUS is authoritative.")).toBeTruthy();
    expect(screen.getByText(/the local log says PASS \(1004.250 s\); docs\/STATUS.md says partial/)).toBeTruthy();
    expect(screen.getAllByText("Started, no result recorded").length).toBeGreaterThan(0);
    expect(screen.getByText("The logged run did not finish")).toBeTruthy();
  });

  it("makes config hashes copyable", async () => {
    const { client } = gateClient();
    renderWith(client, <GateView route={parseRoute("#/gate")} />);
    expect(await screen.findByRole("button", { name: "Copy sha256 of config/generator/default.v1.yaml" })).toBeTruthy();
  });
});
