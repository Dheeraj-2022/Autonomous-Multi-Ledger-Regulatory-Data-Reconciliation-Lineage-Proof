// @vitest-environment jsdom
import { cleanup, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { parseRoute } from "../lib/route";
import * as data from "../test/data";
import { fakeClient, ok, renderWith } from "../test/fakeApi";
import { GoldenDetail, GoldenView } from "./Golden";

afterEach(cleanup);

describe("Golden set", () => {
  it("marks every verdict provisional-L00 and not a Cedar decision", async () => {
    const { client } = fakeClient({ "/golden": ok(data.goldenSummary()), "/runs": ok(data.runs()) });
    renderWith(client, <GoldenView route={parseRoute("#/golden")} />);
    expect(screen.getByText("Verdicts are provisional-L00 labels, not Cedar decisions")).toBeTruthy();
    expect(await screen.findByText("golden-v1-0001")).toBeTruthy();
    expect(screen.getAllByText("provisional-L00").length).toBeGreaterThan(0);
    expect(screen.getAllByText("not a Cedar decision").length).toBeGreaterThan(0);
    expect(screen.getByText("Known gap: v1 has no DENY verdict")).toBeTruthy();
    expect(screen.getByText("Schema-valid (GoldenRecordV1)")).toBeTruthy();
  });

  it("links citations to the inspector only when the source dataset is present locally", async () => {
    const present = fakeClient({ "/golden/golden-v1-0001": ok(data.goldenRecord()), "/runs": ok(data.runs()) });
    renderWith(present.client, <GoldenDetail goldenId="golden-v1-0001" />);
    const links = await screen.findAllByRole("link", { name: "DOC-00000001" });
    // The citation links to the cited line; the evidence chip links to the document.
    expect(links.map((l) => l.getAttribute("href"))).toEqual([`#/evidence/${data.RUN}/DOC-00000001?at=1%3A12`, `#/evidence/${data.RUN}/DOC-00000001`]);
    // The verdict badge and the verdict_provenance field.
    expect(screen.getAllByText("provisional-L00")).toHaveLength(2);
    cleanup();

    const absent = fakeClient({ "/golden/golden-v1-0001": ok(data.goldenRecord()), "/runs": ok(data.runs(false)) });
    renderWith(absent.client, <GoldenDetail goldenId="golden-v1-0001" />);
    expect(await screen.findByText(/citations are not linked/)).toBeTruthy();
    expect(screen.queryAllByRole("link", { name: "DOC-00000001" })).toHaveLength(0);
  });

  it("shows the verdict basis amounts exactly", async () => {
    const { client } = fakeClient({ "/golden/golden-v1-0001": ok(data.goldenRecord()), "/runs": ok(data.runs()) });
    renderWith(client, <GoldenDetail goldenId="golden-v1-0001" />);
    expect((await screen.findByTitle("4162500.00 INR")).textContent).toBe("4162500.00 INR");
    expect(screen.getByTitle("-0.01 INR").textContent).toBe("-0.01 INR");
  });
});
