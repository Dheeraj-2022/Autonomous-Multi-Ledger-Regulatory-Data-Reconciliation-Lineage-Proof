/**
 * Test-only helpers: an ApiClient over a fake fetch that answers from a route table, and a
 * render() that provides it. Nothing outside *.test.tsx imports this file.
 */
import { render, type RenderResult } from "@testing-library/react";
import type { ReactElement } from "react";
import { ApiClient } from "../api/client";
import { ApiContext } from "../api/context";
import type { Meta } from "../api/types";

export type Handler = () => Response;

export const META: Meta = {
  api_version: "v1",
  layer: "L00",
  data_class: "synthetic-sandbox",
  temporal_model: "immutable-artifact",
  label_semantics: null,
  sources: [{ kind: "local-artifact", path: "out/chaos/seed-1-rows-2500/run.json", sha256: "ab".repeat(32) }],
};

export function ok(data: unknown, meta: Partial<Meta> = {}): Handler {
  return () => new Response(JSON.stringify({ meta: { ...META, ...meta }, data }), { status: 200 });
}

export function fail(status: number, code: string, message: string, detail: string | null = null): Handler {
  return () => new Response(JSON.stringify({ error: { code, message, detail } }), { status });
}

/** A client whose fetch answers `${path}${search}` (base stripped) from `routes`; anything else is a loud 599. */
export function fakeClient(routes: Record<string, Handler | Handler[]>): { client: ApiClient; calls: string[] } {
  const calls: string[] = [];
  const queues = new Map(Object.entries(routes).map(([k, v]) => [k, Array.isArray(v) ? [...v] : [v]]));
  const fetchFn: typeof fetch = (input) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const key = url.replace(/^\/api\/v1/, "");
    calls.push(key);
    const queue = queues.get(key);
    const handler = queue === undefined ? undefined : queue.length > 1 ? queue.shift() : queue[0];
    if (handler === undefined) {
      return Promise.resolve(new Response(JSON.stringify({ error: { code: "unexpected_test_request", message: key, detail: null } }), { status: 599 }));
    }
    return Promise.resolve(handler());
  };
  return { client: new ApiClient("/api/v1", fetchFn), calls };
}

export function renderWith(client: ApiClient, ui: ReactElement): RenderResult {
  return render(<ApiContext.Provider value={client}>{ui}</ApiContext.Provider>);
}
