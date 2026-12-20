// @vitest-environment jsdom
import { cleanup, screen } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it } from "vitest";
import { parseRoute } from "../lib/route";
import * as data from "../test/data";
import { fakeClient, ok, renderWith } from "../test/fakeApi";
import { EvidenceInspector, INJECT_NOTE } from "./Evidence";

afterEach(cleanup);
beforeAll(() => {
  Element.prototype.scrollIntoView = (): void => undefined;
});

const LIST = `/runs/${data.RUN}/documents?limit=50`;

function client(): ReturnType<typeof fakeClient> {
  return fakeClient({
    "/runs": ok(data.runs()),
    [LIST]: ok(data.documentPage()),
    [`/runs/${data.RUN}/documents/DOC-00000001`]: ok(data.emailView()),
    [`/runs/${data.RUN}/documents/DOC-00000002`]: ok(data.scannedView()),
  });
}

describe("Evidence inspector", () => {
  it("renders <script> and <img onerror> in evidence as literal text and creates no element", async () => {
    const { client: c } = client();
    const { container } = renderWith(c, <EvidenceInspector route={parseRoute(`#/evidence/${data.RUN}/DOC-00000001`)} runId={data.RUN} docId="DOC-00000001" />);
    expect(await screen.findByText(data.HOSTILE_SCRIPT)).toBeTruthy();
    expect(screen.getByText(data.HOSTILE_IMG)).toBeTruthy();
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("b")).toBeNull();
    expect(screen.getByText('"<b>Bank</b>" <bank@sandbox.invalid>')).toBeTruthy();
    expect((window as unknown as Record<string, unknown>)["__pwned"]).toBeUndefined();
  });

  it("labels the untrusted preview, the fact line and the injection line in words", async () => {
    const { client: c } = client();
    renderWith(c, <EvidenceInspector route={parseRoute(`#/evidence/${data.RUN}/DOC-00000001`)} runId={data.RUN} docId="DOC-00000001" />);
    expect(screen.getByText("Synthetic, untrusted content — rendered as inert text")).toBeTruthy();
    expect(await screen.findByText(INJECT_NOTE)).toBeTruthy();
    expect(screen.getByText("Fact · posted_twice")).toBeTruthy();
    expect(screen.getByText("sha256 verified against the manifest before parsing")).toBeTruthy();
    expect(screen.getByText("Contains prompt-injection test content")).toBeTruthy();
  });

  it("gives scanned PDFs no preview and says OCR is unavailable", async () => {
    const { client: c } = client();
    renderWith(c, <EvidenceInspector route={parseRoute(`#/evidence/${data.RUN}/DOC-00000002`)} runId={data.RUN} docId="DOC-00000002" />);
    expect(await screen.findByText("OCR unavailable — no preview")).toBeTruthy();
    expect(screen.getByText(/OCR is not available in L00/)).toBeTruthy();
    expect(screen.getAllByTitle("1234.50 INR")[0]?.textContent).toBe("1234.50 INR");
  });

  it("lists documents from the API with server facets", async () => {
    const { client: c } = client();
    renderWith(c, <EvidenceInspector route={parseRoute("#/evidence")} runId={undefined} docId={undefined} />);
    expect(await screen.findByText("DOC-00000002")).toBeTruthy();
    expect(screen.getByText(/2 of 2 documents/)).toBeTruthy();
    expect(screen.getByText("Select a document")).toBeTruthy();
  });
});
