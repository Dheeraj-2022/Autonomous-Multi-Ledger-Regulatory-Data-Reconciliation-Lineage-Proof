import { describe, expect, it } from "vitest";
import { splitCsvLine } from "./csv";

describe("splitCsvLine", () => {
  it("splits plain fields and keeps empty ones as empty strings", () => {
    expect(splitCsvLine("GTX0000000001,,1000.00")).toEqual(["GTX0000000001", "", "1000.00"]);
  });

  it("unquotes fields with commas and doubled quotes", () => {
    expect(splitCsvLine('MID0001,"Metro, Tulsi ""Foods""",B_CSV')).toEqual(["MID0001", 'Metro, Tulsi "Foods"', "B_CSV"]);
  });
});
