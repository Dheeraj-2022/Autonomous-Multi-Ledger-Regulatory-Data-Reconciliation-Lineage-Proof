// @vitest-environment jsdom
import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ApiError, type Envelope } from "./client";
import type { Meta } from "./types";
import { all, useResource, type Resource } from "./useResource";

const META: Meta = {
  api_version: "v1",
  layer: "L00",
  data_class: "synthetic-sandbox",
  temporal_model: "immutable-artifact",
  sources: [{ kind: "local-artifact", path: "out/chaos/x/run.json", sha256: "cd".repeat(32) }],
};

function ok<T>(data: T): Promise<Envelope<T>> {
  return Promise.resolve({ meta: META, data });
}

describe("useResource", () => {
  it("starts loading, then holds the data and its meta", async () => {
    const { result } = renderHook(() => useResource("k", () => ok(7)));
    expect(result.current.state).toBe("loading");
    await waitFor(() => {
      expect(result.current.state).toBe("ok");
    });
    const r = result.current;
    if (r.state !== "ok") throw new Error("not ok");
    expect(r.data).toBe(7);
    expect(r.meta[0]?.data_class).toBe("synthetic-sandbox");
  });

  it("surfaces an ApiError and loads again on retry", async () => {
    let calls = 0;
    const load = (): Promise<Envelope<string>> => {
      calls += 1;
      return calls === 1 ? Promise.reject(new ApiError("network", null, "network_error", "down", null)) : ok("back");
    };
    const { result } = renderHook(() => useResource("k", load));
    await waitFor(() => {
      expect(result.current.state).toBe("error");
    });
    const failed = result.current;
    if (failed.state !== "error") throw new Error("not error");
    expect(failed.error.code).toBe("network_error");
    act(() => {
      failed.retry();
    });
    expect(result.current.state).toBe("loading");
    await waitFor(() => {
      expect(result.current.state).toBe("ok");
    });
    expect(calls).toBe(2);
  });

  it("wraps a non-ApiError rejection instead of swallowing it", async () => {
    const { result } = renderHook(() => useResource("k", () => Promise.reject(new Error("boom"))));
    await waitFor(() => {
      expect(result.current.state).toBe("error");
    });
    const r = result.current;
    if (r.state !== "error") throw new Error("not error");
    expect(r.error.kind).toBe("decode");
    expect(r.error.message).toContain("boom");
  });

  it("shows loading (not the old data) as soon as the key changes, and aborts the old request", async () => {
    const signals: AbortSignal[] = [];
    const { result, rerender } = renderHook(({ k }: { k: string }) =>
      useResource(k, (signal) => {
        signals.push(signal);
        return k === "a" ? ok("A") : new Promise<Envelope<string>>(() => undefined);
      }), { initialProps: { k: "a" } });
    await waitFor(() => {
      expect(result.current.state).toBe("ok");
    });
    rerender({ k: "b" });
    expect(result.current.state).toBe("loading");
    expect(signals[0]?.aborted).toBe(true);
  });

  it("aborts the in-flight request on unmount", () => {
    let signal: AbortSignal | undefined;
    const { unmount } = renderHook(() =>
      useResource("k", (s) => {
        signal = s;
        return new Promise<Envelope<number>>(() => undefined);
      }));
    unmount();
    expect(signal?.aborted).toBe(true);
  });
});

describe("all", () => {
  const loaded = <T,>(data: T): Resource<T> => ({ state: "ok", data, meta: [META] });

  it("is ok only when every resource is ok, and keeps every meta", () => {
    const r = all(loaded(1), loaded("x"));
    expect(r.state).toBe("ok");
    if (r.state !== "ok") return;
    expect(r.data).toEqual([1, "x"]);
    expect(r.meta).toHaveLength(2);
  });

  it("reports the first error, and its retry retries every failed resource", () => {
    let retried = 0;
    const failed: Resource<number> = {
      state: "error",
      error: new ApiError("http", 500, "artifact_malformed", "bad", null),
      retry: () => {
        retried += 1;
      },
    };
    const r = all(loaded(1), failed, failed);
    expect(r.state).toBe("error");
    if (r.state !== "error") return;
    expect(r.error.code).toBe("artifact_malformed");
    r.retry();
    expect(retried).toBe(2);
  });

  it("is loading while any resource loads and none failed", () => {
    expect(all(loaded(1), { state: "loading" }).state).toBe("loading");
  });
});
