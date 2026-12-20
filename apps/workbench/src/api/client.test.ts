import { describe, expect, it } from "vitest";
import { ApiClient, ApiError, buildUrl } from "./client";

const META = {
  api_version: "v1",
  layer: "L00",
  data_class: "repository-document",
  temporal_model: "immutable-artifact",
  label_semantics: null,
  sources: [{ kind: "repository", path: "docs/STATUS.md", sha256: "ab".repeat(32) }],
};

interface Seen {
  url: string;
  init: RequestInit | undefined;
}

function fakeFetch(respond: () => Response | Promise<Response>, seen: Seen[] = []): typeof fetch {
  return (input: RequestInfo | URL, init?: RequestInit) => {
    seen.push({ url: input instanceof Request ? input.url : String(input), init });
    return Promise.resolve(respond());
  };
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

async function caught(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof ApiError) return error;
    throw error;
  }
  throw new Error("expected the call to fail, but it returned data");
}

describe("buildUrl", () => {
  it("joins the explicit base, encodes path segments and drops empty query values", () => {
    expect(buildUrl("/api/v1", ["runs", "seed-42-rows-100000", "breaks"], { category: "MISSING_LEG", q: "", in_golden: true, offset: 0, subtype: null })).toBe(
      "/api/v1/runs/seed-42-rows-100000/breaks?category=MISSING_LEG&in_golden=true&offset=0",
    );
  });

  it("strips trailing slashes from the base and percent-encodes hostile segments", () => {
    expect(buildUrl("http://127.0.0.1:8700/api/v1/", ["runs", "../x y"], {})).toBe("http://127.0.0.1:8700/api/v1/runs/..%2Fx%20y");
  });

  it("never sends bitemporal parameters, which L00 refuses", () => {
    expect(buildUrl("/api/v1", ["status"], { offset: 1 })).not.toContain("as_of");
  });
});

describe("ApiClient", () => {
  it("returns the validated envelope from the base it was given", async () => {
    const seen: Seen[] = [];
    const client = new ApiClient("/custom/base", fakeFetch(() => json(200, { meta: META, data: { status: "ok" } }), seen));
    const body = await client.health();
    expect(seen[0]?.url).toBe("/custom/base/health");
    expect(seen[0]?.init?.method).toBe("GET");
    expect(body.meta.data_class).toBe("repository-document");
    expect(body.data.status).toBe("ok");
  });

  it("passes typed query parameters for paged breaks", async () => {
    const seen: Seen[] = [];
    const client = new ApiClient("/api/v1", fakeFetch(() => json(200, { meta: META, data: {} }), seen));
    await client.breaks("seed-1-rows-2500", { key_kind: "TXN", limit: 50, offset: 100 });
    expect(seen[0]?.url).toBe("/api/v1/runs/seed-1-rows-2500/breaks?key_kind=TXN&limit=50&offset=100");
  });

  it("maps the error envelope to an http ApiError with code, status, message and detail", async () => {
    const client = new ApiClient(
      "/api/v1",
      fakeFetch(() =>
        json(404, {
          error: { code: "artifact_unavailable", message: "no dataset", detail: "uv run lp-chaos generate --seed 42 --rows 100000 --force" },
        }),
      ),
    );
    const error = await caught(client.runs());
    expect(error.kind).toBe("http");
    expect(error.status).toBe(404);
    expect(error.code).toBe("artifact_unavailable");
    expect(error.message).toBe("no dataset");
    expect(error.detail).toBe("uv run lp-chaos generate --seed 42 --rows 100000 --force");
  });

  it("reports a network failure as a network ApiError, never as data", async () => {
    const client = new ApiClient("/api/v1", () => Promise.reject(new TypeError("Failed to fetch")));
    const error = await caught(client.status());
    expect(error.kind).toBe("network");
    expect(error.status).toBeNull();
    expect(error.code).toBe("network_error");
    expect(error.message).toContain("Failed to fetch");
  });

  it("reports a non-JSON success body as a decode error", async () => {
    const client = new ApiClient("/api/v1", fakeFetch(() => new Response("<html>proxy page</html>", { status: 200 })));
    const error = await caught(client.status());
    expect(error.kind).toBe("decode");
    expect(error.status).toBe(200);
    expect(error.code).toBe("invalid_json");
  });

  it("reports a JSON body without the {meta, data} envelope as a decode error", async () => {
    for (const body of [{ data: {} }, { meta: META }, { meta: { ...META, api_version: "v2" }, data: {} }, [], null, "text"]) {
      const client = new ApiClient("/api/v1", fakeFetch(() => json(200, body)));
      const error = await caught(client.status());
      expect(error.kind).toBe("decode");
      expect(error.code).toBe("bad_envelope");
    }
  });

  it("reports an error status without the error envelope (e.g. a proxy 502) as an http error", async () => {
    const client = new ApiClient("/api/v1", fakeFetch(() => new Response("Bad Gateway", { status: 502 })));
    const error = await caught(client.status());
    expect(error.kind).toBe("http");
    expect(error.status).toBe(502);
    expect(error.code).toBe("no_error_envelope");
    expect(error.message).toContain("502");
  });

  it("passes the abort signal through and rethrows an abort unchanged", async () => {
    const controller = new AbortController();
    controller.abort();
    const client = new ApiClient("/api/v1", (_input, init) => {
      expect(init?.signal).toBe(controller.signal);
      return Promise.reject(new DOMException("aborted", "AbortError"));
    });
    await expect(client.status(controller.signal)).rejects.toMatchObject({ name: "AbortError" });
  });
});
