// @vitest-environment jsdom
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it } from "vitest";
import { App } from "./app";
import * as data from "./test/data";
import { fakeClient, ok } from "./test/fakeApi";

afterEach(cleanup);
beforeAll(() => {
  Element.prototype.scrollIntoView = (): void => undefined;
  window.scrollTo = (): void => undefined;
});

describe("App shell", () => {
  it("routes by hash, marks the current section and uses the injected client", async () => {
    window.location.hash = "#/golden";
    const { client, calls } = fakeClient({ "/golden": ok(data.goldenSummary()), "/runs": ok(data.runs()) });
    render(<App client={client} />);
    expect(screen.getByRole("link", { name: "Golden set" }).getAttribute("aria-current")).toBe("page");
    expect(await screen.findByText("golden-v1-0001")).toBeTruthy();
    expect(calls).toContain("/golden");
  });

  it("renders an honest not-found page for unknown addresses", () => {
    window.location.hash = "#/nowhere";
    const { client } = fakeClient({});
    render(<App client={client} />);
    expect(screen.getByText("There is no workbench page at this address")).toBeTruthy();
  });

  it("follows hash changes", async () => {
    window.location.hash = "#/nowhere";
    const { client } = fakeClient({ "/runs": ok(data.runs(false)) });
    render(<App client={client} />);
    await act(async () => {
      window.location.hash = "#/runs";
      window.dispatchEvent(new HashChangeEvent("hashchange"));
      await Promise.resolve();
    });
    expect(await screen.findByText("No dataset has been generated yet")).toBeTruthy();
  });
});
