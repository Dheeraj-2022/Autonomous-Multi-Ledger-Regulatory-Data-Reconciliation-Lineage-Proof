// @vitest-environment jsdom
import { cleanup, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { parseRoute } from "../lib/route";
import * as data from "../test/data";
import { fakeClient, ok, renderWith } from "../test/fakeApi";
import { BreakDetailView, BreakExplorer, filtersFromRoute } from "./Breaks";

afterEach(cleanup);

const LIST = `/runs/${data.RUN}/breaks?limit=50`;

describe("Break explorer", () => {
  it("shows the ground-truth banner and money as the exact string with its currency", async () => {
    const { client } = fakeClient({ "/runs": ok(data.runs()), [LIST]: ok(data.breakPage()) });
    renderWith(client, <BreakExplorer route={parseRoute("#/breaks")} />);
    expect(screen.getByText("Generator ground truth — not a detected break")).toBeTruthy();
    expect(screen.getByText(/Manifest labels are synthetic test labels/)).toBeTruthy();
    const cell = await screen.findByTitle("1234.50 INR");
    expect(cell.textContent).toBe("+1234.50 INR");
    // Four fractional digits stay four: no rounding to the currency's minor units in the UI.
    expect(screen.getByTitle("98765.4321 KWD").textContent).toBe("98765.4321 KWD");
  });

  it("sends validated filters to the API and refuses unknown values instead of dropping them", async () => {
    const { client, calls } = fakeClient({
      "/runs": ok(data.runs()),
      [`/runs/${data.RUN}/breaks?limit=50&category=MISSING_LEG&key_kind=BATCH&in_golden=false&offset=50`]: ok(data.breakPage()),
    });
    renderWith(client, <BreakExplorer route={parseRoute("#/breaks?category=MISSING_LEG&kind=BATCH&golden=0&offset=50")} />);
    expect(await screen.findByText("BATCH:SB00000015")).toBeTruthy();
    cleanup();
    renderWith(client, <BreakExplorer route={parseRoute("#/breaks?category=NOT_A_CATEGORY")} />);
    expect(await screen.findByText("These filters are not valid")).toBeTruthy();
    expect(screen.getByText("category=NOT_A_CATEGORY")).toBeTruthy();
    expect(calls.some((c) => c.includes("NOT_A_CATEGORY"))).toBe(false);
  });

  it("maps every route filter exactly", () => {
    expect(filtersFromRoute(new URLSearchParams("subtype=gst_rounding&q=SB0001&golden=1")).query).toEqual({
      limit: 50,
      subtype: "gst_rounding",
      q: "SB0001",
      in_golden: true,
    });
    expect(filtersFromRoute(new URLSearchParams("offset=-1&kind=X")).invalid).toEqual(["kind=X", "offset=-1"]);
  });

  it("with no dataset shows the create command", async () => {
    const { client } = fakeClient({ "/runs": ok(data.runs(false)) });
    renderWith(client, <BreakExplorer route={parseRoute("#/breaks")} />);
    expect(await screen.findByText("No dataset has been generated yet")).toBeTruthy();
    expect(screen.getByText(data.CREATE)).toBeTruthy();
  });
});

describe("Break detail", () => {
  it("shows refs, findings and the exact delta, under the ground-truth banner", async () => {
    const { client } = fakeClient({ [`/runs/${data.RUN}/breaks/gt-000001`]: ok(data.breakDetail(), { label_semantics: "Generator ground truth (manifest.v1)." }) });
    renderWith(client, <BreakDetailView runId={data.RUN} breakId="gt-000001" />);
    expect(await screen.findByText("Generator ground truth — not a detected break")).toBeTruthy();
    expect(screen.getAllByText(/Generator ground truth \(manifest.v1\)\./).length).toBeGreaterThan(0);
    expect(screen.getByText("JE00000001:2")).toBeTruthy();
    expect(screen.getByText("bank_leg_present")).toBeTruthy();
    expect(screen.getAllByTitle("1234.50 INR")[0]?.textContent).toBe("+1234.50 INR");
    expect(screen.getByText(/No bank line/)).toBeTruthy();
  });
});
