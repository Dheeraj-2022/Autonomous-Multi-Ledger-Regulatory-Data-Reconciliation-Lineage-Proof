import { describe, expect, it } from "vitest";
import { buildGenerateCommand, defaultGenerateForm, validateRate } from "./generateCommand";

describe("buildGenerateCommand", () => {
  it("reproduces the gate's generate step from the defaults", () => {
    const result = buildGenerateCommand({ ...defaultGenerateForm(), force: true });
    expect(result.errors).toEqual({});
    expect(result.argv).toEqual([
      "uv", "run", "lp-chaos", "generate", "--seed", "42", "--rows", "100000", "--force",
    ]);
    expect(result.outDir).toBe("out/chaos/seed-42-rows-100000");
  });

  it("only emits flags the real CLI accepts", () => {
    const result = buildGenerateCommand({
      ...defaultGenerateForm(),
      seed: "7",
      rows: "2500",
      evidence: "none",
      injectionRate: "0.01",
      minPerSubtype: "3",
      workers: "2",
      out: "out/chaos/demo",
    });
    expect(result.errors).toEqual({});
    expect(result.argv.slice(4)).toEqual([
      "--seed", "7", "--rows", "2500", "--evidence", "none", "--injection-rate", "0.01",
      "--min-per-subtype", "3", "--workers", "2", "--out", "out/chaos/demo",
    ]);
  });

  it("reports each invalid field like the CLI's validators", () => {
    const result = buildGenerateCommand({
      ...defaultGenerateForm(),
      seed: "-1",
      rows: "0",
      workers: "1.5",
      minPerSubtype: "abc",
      injectionRate: "1.5",
    });
    expect(Object.keys(result.errors).sort()).toEqual([
      "injectionRate", "minPerSubtype", "rows", "seed", "workers",
    ]);
    expect(result.argv).toEqual([]);
  });

  it("quotes paths with spaces or shell metacharacters", () => {
    const result = buildGenerateCommand({ ...defaultGenerateForm(), out: "out/my data&co" });
    expect(result.display).toContain("--out 'out/my data&co'");
  });
});

describe("validateRate", () => {
  it("accepts decimal fractions in 0..1 including exponent form", () => {
    for (const ok of ["0", "0.005", "5e-3", "1", "1.000", ".5", "+0.25"]) {
      expect(validateRate(ok)).toBeNull();
    }
  });

  it("rejects negatives, values above one and non-numbers", () => {
    for (const bad of ["-0.1", "-0", "1.0000001", "2", "NaN", "inf", "0,5", ""]) {
      expect(validateRate(bad)).not.toBeNull();
    }
  });
});
