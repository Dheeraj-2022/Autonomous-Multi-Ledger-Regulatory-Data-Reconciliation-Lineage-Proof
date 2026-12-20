import { describe, expect, it } from "vitest";
import { FixtureDataSource, UnavailableError, checkShape } from "./source";

function fakeFetch(routes: Record<string, unknown>): { fetcher: typeof fetch; calls: string[] } {
  const calls: string[] = [];
  const fetcher = ((input: string | URL | Request) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    calls.push(url);
    const key = Object.keys(routes).find((k) => url.endsWith(k));
    if (key === undefined) return Promise.resolve(new Response("", { status: 404 }));
    const body = routes[key];
    if (typeof body === "number") return Promise.resolve(new Response("", { status: body }));
    return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
  }) as typeof fetch;
  return { fetcher, calls };
}

describe("FixtureDataSource", () => {
  it("treats a missing optional dataset snapshot as unavailable, not as an error", async () => {
    const { fetcher } = fakeFetch({});
    const source = new FixtureDataSource("./", fetcher);
    await expect(source.run()).resolves.toBeNull();
    await expect(source.breaks()).resolves.toBeNull();
    await expect(source.gateLog()).resolves.toEqual({ present: false, report_present: false });
  });

  it("fails loudly when a required repository fixture is missing", async () => {
    const { fetcher } = fakeFetch({});
    await expect(new FixtureDataSource("./", fetcher).status()).rejects.toBeInstanceOf(UnavailableError);
  });

  it("rejects a fixture that lacks the keys its type promises", async () => {
    const { fetcher } = fakeFetch({ "golden.json": { records: [] } });
    await expect(new FixtureDataSource("./", fetcher).golden()).rejects.toThrow(/source_run/);
  });

  it("caches each fixture and refuses ids that are not document ids", async () => {
    const { fetcher, calls } = fakeFetch({ "status.json": { steps: [], provenance: { sources: [] } } });
    const source = new FixtureDataSource("./", fetcher);
    await source.status();
    await source.status();
    expect(calls).toEqual(["./fixtures/status.json"]);
    await expect(source.evidence("../status")).rejects.toBeInstanceOf(RangeError);
  });

  it("retries after a transient failure", async () => {
    let fail = true;
    const fetcher = (() => {
      const res = fail ? new Response("", { status: 500 }) : new Response('{"files":[]}', { status: 200 });
      fail = false;
      return Promise.resolve(res);
    }) as typeof fetch;
    const source = new FixtureDataSource("./", fetcher);
    await expect(source.configs()).rejects.toBeInstanceOf(UnavailableError);
    await expect(source.configs()).resolves.toEqual({ files: [] });
  });
});

describe("checkShape", () => {
  it("rejects arrays and primitives", () => {
    expect(() => checkShape([], "x", [])).toThrow(TypeError);
    expect(() => checkShape("text", "x", [])).toThrow(TypeError);
  });
});
