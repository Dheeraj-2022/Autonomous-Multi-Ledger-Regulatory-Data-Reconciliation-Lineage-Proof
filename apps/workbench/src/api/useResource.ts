/**
 * Load one API response into React state: loading, ok (data and meta) or error (with retry).
 * A change of `key` reloads; the previous request is aborted and its data is never shown for
 * the new key. Unmounting aborts too. Errors are always ApiError; nothing is ever substituted.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, type Envelope } from "./client";
import type { Meta } from "./types";

export type Resource<T> =
  | { readonly state: "loading" }
  | { readonly state: "ok"; readonly data: T; readonly meta: readonly Meta[] }
  | { readonly state: "error"; readonly error: ApiError; readonly retry: () => void };

type Settled<T> = { readonly key: string; readonly attempt: number } & (
  | { readonly state: "ok"; readonly data: T; readonly meta: Meta }
  | { readonly state: "error"; readonly error: ApiError }
);

function asApiError(reason: unknown): ApiError {
  if (reason instanceof ApiError) return reason;
  const message = reason instanceof Error ? reason.message : String(reason);
  return new ApiError("decode", null, "client_error", `Unexpected client error: ${message}`, null);
}

export function useResource<T>(key: string, load: (signal: AbortSignal) => Promise<Envelope<T>>): Resource<T> {
  const loader = useRef(load);
  loader.current = load;
  const [attempt, setAttempt] = useState(0);
  const [settled, setSettled] = useState<Settled<T> | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    loader.current(controller.signal).then(
      (body) => {
        if (!controller.signal.aborted) setSettled({ key, attempt, state: "ok", data: body.data, meta: body.meta });
      },
      (reason: unknown) => {
        if (!controller.signal.aborted) setSettled({ key, attempt, state: "error", error: asApiError(reason) });
      },
    );
    return () => {
      controller.abort();
    };
  }, [key, attempt]);

  const retry = useCallback(() => {
    setAttempt((n) => n + 1);
  }, []);

  if (settled?.key !== key || settled.attempt !== attempt) return { state: "loading" };
  if (settled.state === "error") return { state: "error", error: settled.error, retry };
  return { state: "ok", data: settled.data, meta: [settled.meta] };
}

type Values<R extends readonly Resource<unknown>[]> = { -readonly [K in keyof R]: R[K] extends Resource<infer T> ? T : never };

/** Several resources as one: the first error wins (retry retries every failed one), then loading, then ok. */
export function all<const R extends readonly Resource<unknown>[]>(...resources: R): Resource<Values<R>> {
  const failed = resources.filter((r): r is Extract<R[number], { state: "error" }> => r.state === "error");
  const first = failed[0];
  if (first !== undefined) {
    return {
      state: "error",
      error: first.error,
      retry: () => {
        for (const r of failed) r.retry();
      },
    };
  }
  if (resources.some((r) => r.state === "loading")) return { state: "loading" };
  const ok = resources as readonly Extract<Resource<unknown>, { state: "ok" }>[];
  return { state: "ok", data: ok.map((r) => r.data) as Values<R>, meta: ok.flatMap((r) => r.meta) };
}
