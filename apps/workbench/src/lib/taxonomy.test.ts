import { readFile } from "node:fs/promises";
import { describe, expect, it } from "vitest";
import { CATEGORIES, SUBTYPES } from "./taxonomy";

interface EnumSchema {
  enum: string[];
}

async function contractEnum(name: string): Promise<string[]> {
  const text = await readFile(new URL("../api/openapi.json", import.meta.url), "utf8");
  const doc = JSON.parse(text) as { components: { schemas: Record<string, EnumSchema> } };
  const schema = doc.components.schemas[name];
  if (schema === undefined) throw new Error(`no ${name} in openapi.json`);
  return schema.enum;
}

describe("taxonomy mirror (C-1)", () => {
  it("has exactly the 7 categories of the API contract, in C-1 order", async () => {
    expect([...CATEGORIES]).toEqual(await contractEnum("BreakCategory"));
  });

  it("has exactly the 12 sub-types of the API contract", async () => {
    expect(SUBTYPES.map((s) => s.id)).toEqual(await contractEnum("BreakSubtype"));
  });
});
