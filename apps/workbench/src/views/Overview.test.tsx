// @vitest-environment jsdom
import { cleanup, fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import * as data from "../test/data";
import { fail, fakeClient, ok, renderWith } from "../test/fakeApi";
import { Overview } from "./Overview";

afterEach(cleanup);

describe("Overview", () => {
  it("shows loading first, then the STATUS layer state and gate steps as text", async () => {
    const { client } = fakeClient({
      "/status": ok(data.status(), { data_class: "repository-document" }),
      "/capabilities": ok(data.capabilities(), { data_class: "service-disclosure" }),
      "/runs": ok(data.runs(false)),
    });
    renderWith(client, <Overview />);
    expect(screen.getByText(/Loading layer status/)).toBeTruthy();
    expect(await screen.findByText("Layer state: Built; exit gate implemented, full end-to-end run pending")).toBeTruthy();
    // State is words, not colour: every pill carries its label.
    expect(screen.getAllByText("Exit gate pending").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Partial").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Not run").length).toBeGreaterThan(0);
    expect(screen.getAllByText(/2 passed · 1 partial · 1 not run/).length).toBeGreaterThan(0);
    expect(screen.getByText(/Nothing on this page claims the L00 exit gate has passed/)).toBeTruthy();
  });

  it("lists unavailable capabilities with their owning layer", async () => {
    const { client } = fakeClient({ "/status": ok(data.status()), "/capabilities": ok(data.capabilities()), "/runs": ok(data.runs(false)) });
    renderWith(client, <Overview />);
    expect(await screen.findByText("Owned by L01")).toBeTruthy();
    expect(screen.getByText("Ingestion")).toBeTruthy();
  });

  it("with no dataset shows the exact create command instead of demo data (W2)", async () => {
    const { client } = fakeClient({ "/status": ok(data.status()), "/capabilities": ok(data.capabilities()), "/runs": ok(data.runs(false)) });
    renderWith(client, <Overview />);
    expect(await screen.findByText("No dataset has been generated on this machine")).toBeTruthy();
    expect(screen.getByText(data.CREATE)).toBeTruthy();
  });

  it("shows the API error with code and Retry, and recovers on Retry without inventing data", async () => {
    const { client, calls } = fakeClient({
      "/status": [fail(500, "artifact_malformed", "docs/STATUS.md gate table header changed"), ok(data.status())],
      "/capabilities": ok(data.capabilities()),
      "/runs": ok(data.runs(false)),
    });
    renderWith(client, <Overview />);
    expect(await screen.findByText("docs/STATUS.md gate table header changed")).toBeTruthy();
    expect(screen.getByText("artifact_malformed")).toBeTruthy();
    expect(screen.queryByText(/Layer state:/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText(/Layer state: Built/)).toBeTruthy();
    expect(calls.filter((c) => c === "/status")).toHaveLength(2);
  });

  it("tells the operator to start the API when it is unreachable", async () => {
    const offline = new ApiClient("/api/v1", () => Promise.reject(new TypeError("Failed to fetch")));
    renderWith(offline, <Overview />);
    expect(await screen.findByText(/The API could not be reached/)).toBeTruthy();
    expect(screen.getByText("uv run --frozen lp-api serve")).toBeTruthy();
  });
});
