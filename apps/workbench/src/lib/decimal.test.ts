import { describe, expect, it } from "vitest";
import { absDecimal, compareDecimal, formatDecimal, isDecimalString, parseDecimal } from "./decimal";

describe("parseDecimal", () => {
  it("keeps every digit of a long amount exactly", () => {
    const big = "12345678901234567890123456.1234567891";
    const d = parseDecimal(big);
    expect(d.units).toBe(123456789012345678901234561234567891n);
    expect(d.scale).toBe(10);
  });

  it("rejects floats in exponent form, grouping and empty input", () => {
    for (const bad of ["1e3", "1,000.00", "", "-", ".5", "1.", "NaN", "0x10"]) {
      expect(() => parseDecimal(bad)).toThrow();
      expect(isDecimalString(bad)).toBe(false);
    }
  });
});

describe("compareDecimal", () => {
  it("orders across different scales without rounding", () => {
    expect(compareDecimal("1607.94", "1607.940")).toBe(0);
    expect(compareDecimal("0.10", "0.1000000001")).toBe(-1);
    expect(compareDecimal("-425565.22", "1.00")).toBe(-1);
    expect(compareDecimal("4162500.00", "4101255.56")).toBe(1);
  });

  it("distinguishes values a binary float would merge", () => {
    // 2^53 + 1 is not representable as a double.
    expect(compareDecimal("9007199254740993.00", "9007199254740992.00")).toBe(1);
  });
});

describe("absDecimal", () => {
  it("drops only the sign", () => {
    expect(absDecimal("-425565.22")).toBe("425565.22");
    expect(absDecimal("0.01")).toBe("0.01");
    expect(absDecimal("-0.00")).toBe("0.00");
  });
});

describe("formatDecimal", () => {
  it("groups thousands and preserves every fractional digit", () => {
    expect(formatDecimal("-425565.22")).toBe("−425,565.22");
    expect(formatDecimal("4162500.00")).toBe("4,162,500.00");
    expect(formatDecimal("0.0000000001")).toBe("0.0000000001");
    expect(formatDecimal("999")).toBe("999");
  });

  it("can show an explicit plus sign for signed deltas", () => {
    expect(formatDecimal("1607.94", { signed: true })).toBe("+1,607.94");
    expect(formatDecimal("0.00", { signed: true })).toBe("0.00");
  });
});
