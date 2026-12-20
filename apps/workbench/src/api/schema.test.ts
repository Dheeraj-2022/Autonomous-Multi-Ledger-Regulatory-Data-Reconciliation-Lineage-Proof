import { readFile } from "node:fs/promises";
import { describe, expect, it } from "vitest";
import { OUTPUT, SNAPSHOT, render } from "../../scripts/gen-api.mjs";

describe("generated API types (W4)", () => {
  it("schema.d.ts is exactly what openapi-typescript renders from the committed openapi.json", async () => {
    const expected = await render(await readFile(SNAPSHOT, "utf8"));
    const actual = await readFile(OUTPUT, "utf8");
    expect(actual).toBe(expected);
  }, 30_000);

  it("the published contract carries the real error envelope, never FastAPI's 422", async () => {
    const text = await readFile(OUTPUT, "utf8");
    expect(text).toContain('ErrorResponse: {');
    expect(text).not.toContain("HTTPValidationError");
    expect(text).not.toMatch(/\b422:/);
  });
});
