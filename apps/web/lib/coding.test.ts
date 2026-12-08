import { describe, expect, it } from "vitest";
import { clock, runSummary, show } from "./coding";

describe("coding round helpers", () => {
  it("formats the timer", () => {
    expect(clock(0)).toBe("0:00");
    expect(clock(125)).toBe("2:05");
    expect(clock(1500)).toBe("25:00");
    expect(clock(-30)).toBe("-0:30");
  });

  it("summarises a run", () => {
    expect(runSummary({ status: "ok", passed: 9, total: 9, message: "" })).toBe("All 9 tests passed.");
    expect(runSummary({ status: "ok", passed: 3, total: 9, message: "" })).toBe("3 of 9 tests passed.");
    expect(runSummary({ status: "timeout", passed: 0, total: 9, message: "" })).toContain("Time limit");
    expect(runSummary({ status: "memory_limit", passed: 0, total: 1, message: "" })).toContain("128 MB");
    expect(runSummary({ status: "compile_error", passed: 0, total: 9, message: "SyntaxError" })).toContain("SyntaxError");
  });

  it("shows values in the candidate's language", () => {
    expect(show([3, null, true], "python")).toBe("[3, None, True]");
    expect(show([3, null, true], "javascript")).toBe("[3,null,true]");
    expect(show(["null", false], "python")).toBe('["null", False]');
  });
});
