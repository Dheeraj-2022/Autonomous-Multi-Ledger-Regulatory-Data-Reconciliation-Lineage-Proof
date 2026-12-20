import { describe, expect, it } from "vitest";
import { plainInline, tokenizeInline } from "./inline";

describe("tokenizeInline", () => {
  it("splits code and bold spans from text", () => {
    expect(tokenizeInline("**PASS**: run `make gate-L00` now")).toEqual([
      { kind: "bold", text: "PASS" },
      { kind: "text", text: ": run " },
      { kind: "code", text: "make gate-L00" },
      { kind: "text", text: " now" },
    ]);
  });

  it("treats HTML as plain text", () => {
    expect(tokenizeInline("<img src=x onerror=alert(1)>")).toEqual([{ kind: "text", text: "<img src=x onerror=alert(1)>" }]);
  });

  it("strips markers for plain contexts", () => {
    expect(plainInline("**not run at 100K**. `x`")).toBe("not run at 100K. x");
  });
});
