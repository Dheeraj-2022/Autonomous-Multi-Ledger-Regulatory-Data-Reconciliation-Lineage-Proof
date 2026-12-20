import { useEffect, useState } from "preact/hooks";

export type Resource<T> =
  | { state: "loading" }
  | { state: "ready"; data: T }
  | { state: "error"; error: string };

/** Load one async value; re-runs when `key` changes and ignores stale responses. */
export function useResource<T>(load: () => Promise<T>, key: string): Resource<T> {
  const [resource, setResource] = useState<Resource<T>>({ state: "loading" });
  useEffect(() => {
    let live = true;
    setResource({ state: "loading" });
    load().then(
      (data) => {
        if (live) setResource({ state: "ready", data });
      },
      (error: unknown) => {
        if (live) setResource({ state: "error", error: error instanceof Error ? error.message : String(error) });
      },
    );
    return () => {
      live = false;
    };
    // `load` is recreated each render; `key` identifies what it loads.
  }, [key]);
  return resource;
}

/** Combine resources: ready only when all are ready; the first error wins. */
export function all<A, B>(a: Resource<A>, b: Resource<B>): Resource<[A, B]>;
export function all<A, B, C>(a: Resource<A>, b: Resource<B>, c: Resource<C>): Resource<[A, B, C]>;
export function all(...items: Resource<unknown>[]): Resource<unknown[]> {
  const error = items.find((r) => r.state === "error");
  if (error?.state === "error") return error;
  if (items.some((r) => r.state === "loading")) return { state: "loading" };
  return { state: "ready", data: items.map((r) => (r.state === "ready" ? r.data : undefined)) };
}
