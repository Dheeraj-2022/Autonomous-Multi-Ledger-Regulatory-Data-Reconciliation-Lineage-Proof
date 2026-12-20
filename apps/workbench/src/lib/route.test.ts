import { describe, expect, it } from "vitest";
import { href, parseRoute, withQuery } from "./route";

describe("routes", () => {
  it("round-trips a break key with a colon and a filter", () => {
    const link = href(["breaks", "BATCH:SB00000023"], { category: "MISSING_LEG", q: undefined });
    expect(link).toBe("#/breaks/BATCH%3ASB00000023?category=MISSING_LEG");
    const route = parseRoute(link);
    expect(route.segments).toEqual(["breaks", "BATCH:SB00000023"]);
    expect(route.query.get("category")).toBe("MISSING_LEG");
  });

  it("parses the empty hash as the overview", () => {
    expect(parseRoute("").segments).toEqual([]);
    expect(parseRoute("#/").segments).toEqual([]);
  });

  it("replaces one filter and resets the page", () => {
    const route = parseRoute("#/breaks?subtype=gst_rounding&page=3");
    expect(withQuery(route, "kind", "TXN")).toBe("#/breaks?subtype=gst_rounding&kind=TXN");
    expect(withQuery(route, "subtype", "")).toBe("#/breaks");
    expect(withQuery(route, "page", "2")).toBe("#/breaks?subtype=gst_rounding&page=2");
  });

  it("resets the server-side offset when a filter changes, but not when paging", () => {
    const route = parseRoute("#/breaks?run=seed-42-rows-100000&offset=100");
    expect(withQuery(route, "category", "MISSING_LEG")).toBe("#/breaks?run=seed-42-rows-100000&category=MISSING_LEG");
    expect(withQuery(route, "offset", "150")).toBe("#/breaks?run=seed-42-rows-100000&offset=150");
  });

  it("survives a malformed escape", () => {
    expect(parseRoute("#/breaks/%E0%A4%A").segments).toEqual(["breaks", "%E0%A4%A"]);
  });
});
