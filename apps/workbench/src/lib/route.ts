/**
 * Hash routes: `#/breaks/BATCH%3ASB00000023?category=MISSING_LEG`. Filters live in the
 * query so every view an operator sees is a shareable link.
 */

export interface Route {
  readonly segments: readonly string[];
  readonly query: URLSearchParams;
}

export function parseRoute(hash: string): Route {
  const body = hash.replace(/^#\/?/, "");
  const q = body.indexOf("?");
  const path = q === -1 ? body : body.slice(0, q);
  const query = new URLSearchParams(q === -1 ? "" : body.slice(q + 1));
  const segments = path
    .split("/")
    .filter((s) => s !== "")
    .map((s) => {
      try {
        return decodeURIComponent(s);
      } catch {
        return s;
      }
    });
  return { segments, query };
}

export function href(
  segments: readonly string[],
  query: Record<string, string | undefined> | URLSearchParams = {},
): string {
  const path = segments.map((s) => encodeURIComponent(s)).join("/");
  const params =
    query instanceof URLSearchParams
      ? new URLSearchParams(query)
      : new URLSearchParams(
          Object.entries(query).filter((e): e is [string, string] => e[1] !== undefined && e[1] !== ""),
        );
  const qs = params.toString();
  return `#/${path}${qs === "" ? "" : `?${qs}`}`;
}

const PAGING_KEYS = ["page", "offset"];

/** The same route with one query key replaced (or removed when the value is empty). A filter change resets paging. */
export function withQuery(route: Route, key: string, value: string | undefined): string {
  const next = new URLSearchParams(route.query);
  if (value === undefined || value === "") next.delete(key);
  else next.set(key, value);
  if (!PAGING_KEYS.includes(key)) for (const k of PAGING_KEYS) next.delete(k);
  return href(route.segments, next);
}
