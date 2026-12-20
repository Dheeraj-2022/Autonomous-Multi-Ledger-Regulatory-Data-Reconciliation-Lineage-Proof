import type { ManifestBreak } from "../data/types";
import { absDecimal, compareDecimal } from "./decimal";

export interface BreakFilter {
  category?: string;
  subtype?: string;
  kind?: string;
  golden?: boolean;
  q?: string;
}

export type BreakSort = "key" | "date" | "delta";

export function filterFromQuery(query: URLSearchParams): BreakFilter {
  const filter: BreakFilter = {};
  const category = query.get("category");
  const subtype = query.get("subtype");
  const kind = query.get("kind");
  const q = query.get("q");
  if (category !== null && category !== "") filter.category = category;
  if (subtype !== null && subtype !== "") filter.subtype = subtype;
  if (kind !== null && kind !== "") filter.kind = kind;
  if (query.get("golden") === "1") filter.golden = true;
  if (q !== null && q.trim() !== "") filter.q = q.trim();
  return filter;
}

/** Every reference a break carries in this snapshot (lists are capped; see list_cap). */
function references(b: ManifestBreak): string[] {
  return [
    b.break_key,
    b.break_id,
    b.batch_id ?? "",
    b.golden_id ?? "",
    ...b.gateway_txn_ids.items,
    ...b.bank_line_refs.items,
    ...b.gl_line_refs.items,
    ...b.evidence_doc_ids,
  ];
}

export function matchesBreak(b: ManifestBreak, f: BreakFilter): boolean {
  if (f.category !== undefined && b.category !== f.category) return false;
  if (f.subtype !== undefined && b.subtype !== f.subtype) return false;
  if (f.kind !== undefined && b.key_kind !== f.kind) return false;
  if (f.golden === true && b.golden_id === null) return false;
  if (f.q !== undefined) {
    const needle = f.q.toUpperCase();
    if (!references(b).some((r) => r.toUpperCase().includes(needle))) return false;
  }
  return true;
}

/** Exact ordering; a break without a delta (a lag) sorts after every amount. */
function byAbsDelta(a: ManifestBreak, b: ManifestBreak): number {
  if (a.delta_amount === null || b.delta_amount === null) {
    return Number(a.delta_amount === null) - Number(b.delta_amount === null);
  }
  return compareDecimal(absDecimal(b.delta_amount), absDecimal(a.delta_amount));
}

export function sortBreaks(rows: readonly ManifestBreak[], sort: BreakSort): ManifestBreak[] {
  const copy = [...rows];
  const byKey = (a: ManifestBreak, b: ManifestBreak): number =>
    a.break_key < b.break_key ? -1 : a.break_key > b.break_key ? 1 : 0;
  if (sort === "key") return copy.sort(byKey);
  if (sort === "date") {
    return copy.sort((a, b) => (a.valid_date === b.valid_date ? byKey(a, b) : a.valid_date < b.valid_date ? -1 : 1));
  }
  return copy.sort((a, b) => byAbsDelta(a, b) || byKey(a, b));
}

export function countBy<T>(rows: readonly T[], key: (row: T) => string): Map<string, number> {
  const counts = new Map<string, number>();
  for (const row of rows) counts.set(key(row), (counts.get(key(row)) ?? 0) + 1);
  return counts;
}

export function paginate<T>(rows: readonly T[], page: number, size: number): { items: T[]; page: number; pages: number } {
  const pages = Math.max(1, Math.ceil(rows.length / size));
  const current = Math.min(Math.max(1, page), pages);
  return { items: rows.slice((current - 1) * size, current * size), page: current, pages };
}
