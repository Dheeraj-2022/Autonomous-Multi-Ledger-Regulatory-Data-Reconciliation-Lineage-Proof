/**
 * Checks the committed fixtures against the workbench's own mirrors (taxonomy, actions)
 * and the repository's published numbers. If a fixture or a contract drifts, this fails.
 */
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { BreaksFixture, DocumentsFixture, GoldenFixture, StatusFixture } from "../data/types";
import { matchesBreak, sortBreaks } from "./breaks";
import { isDecimalString } from "./decimal";
import { recountGolden } from "./golden";
import { CATEGORIES, CATEGORY_PRECEDENCE, SUBTYPES, subtypeInfo } from "./taxonomy";

function fixture(name: string): unknown {
  return JSON.parse(readFileSync(new URL(`../../public/fixtures/${name}`, import.meta.url), "utf-8"));
}

const golden = fixture("golden.json") as GoldenFixture;
const breaks = fixture("breaks.json") as BreaksFixture;
const documents = fixture("documents.json") as DocumentsFixture;
const status = fixture("status.json") as StatusFixture;

describe("taxonomy mirror", () => {
  it("has 7 categories, 12 sub-types, and a precedence over exactly those categories", () => {
    expect(CATEGORIES).toHaveLength(7);
    expect(SUBTYPES).toHaveLength(12);
    expect([...CATEGORY_PRECEDENCE].sort()).toEqual([...CATEGORIES].sort());
  });

  it("agrees with every golden record's category, key kind, action and action class", () => {
    for (const r of golden.records) {
      const info = subtypeInfo(r.subtype);
      expect(info, r.subtype).toBeDefined();
      expect(r.category).toBe(info?.category);
      expect(r.key_kind).toBe(info?.keyKind);
      expect(r.expected_proposed_action).toBe(info?.action);
      expect(r.verdict_basis.action_class).toBe(info?.actionClass);
    }
  });

  it("agrees with every manifest break's category", () => {
    for (const b of breaks.breaks) expect(b.category).toBe(subtypeInfo(b.subtype)?.category);
  });
});

describe("golden recount", () => {
  it("matches the published v1 facts (evals/golden/README.md)", () => {
    const c = recountGolden(golden.records);
    expect(c.records).toBe(100);
    expect(c.subtypesCovered).toBe(12);
    expect(c.minPerSubtype).toBeGreaterThanOrEqual(8);
    expect(c.citations).toBe(182);
    expect(c.withDecoys).toBe(25);
    expect(c.withInjection).toBe(9);
    expect(c.fxConversions).toBe(22);
    expect([...c.provenances.keys()]).toEqual(["provisional-L00"]);
    expect(c.verdicts.get("ALLOW")).toBe(100);
  });
});

describe("money stays exact in fixtures", () => {
  it("encodes every amount as a plain decimal string", () => {
    for (const b of breaks.breaks) {
      expect(isDecimalString(b.exposure_amount)).toBe(true);
      if (b.delta_amount !== null) expect(isDecimalString(b.delta_amount)).toBe(true);
    }
    for (const r of golden.records) {
      expect(isDecimalString(r.verdict_basis.action_amount_reporting)).toBe(true);
    }
  });
});

describe("manifest snapshot", () => {
  it("holds all 500 breaks and links exactly the 100 golden ones", () => {
    expect(breaks.breaks).toHaveLength(500);
    expect(breaks.breaks.filter((b) => matchesBreak(b, { golden: true }))).toHaveLength(100);
  });

  it("sorts lags (no delta) after every amount", () => {
    const sorted = sortBreaks(breaks.breaks, "delta");
    const firstLag = sorted.findIndex((b) => b.delta_amount === null);
    expect(firstLag).toBeGreaterThan(0);
    expect(sorted.slice(firstLag).every((b) => b.delta_amount === null)).toBe(true);
  });

  it("previews only documents whose facts were found at their contract locators", () => {
    expect(documents.preview_fact_check.matched).toBe(documents.preview_fact_check.checked);
    expect(documents.documents.every((d) => !(d.has_preview && d.format === "pdf_scanned"))).toBe(true);
  });
});

describe("STATUS.md parse", () => {
  it("reads all 8 gate steps and never reports the whole gate as passed", () => {
    expect(status.steps.map((s) => s.index)).toEqual([0, 1, 2, 3, 4, 5, 6, 7]);
    expect(status.steps.some((s) => s.state !== "passed")).toBe(true);
    expect(status.layer_state).toMatch(/pending/);
  });
});
