import { describe, expect, it } from "vitest";
import { dueLabel, reviewLabel } from "./practice";

const now = new Date(2026, 11, 8, 10, 0);   // 8 Dec 2026, 10:00 local time
const at = (days: number, hour = 10, minute = 0) => new Date(2026, 11, 8 + days, hour, minute).toISOString();

describe("dueLabel", () => {
  it("counts calendar days ahead", () => {
    expect(dueLabel(at(1, 9), now)).toBe("Due tomorrow");
    expect(dueLabel(at(3), now)).toBe("Due in 3 days");
    expect(dueLabel(at(0, 18), now)).toBe("Due later today");
  });
  it("says when a review is due or overdue", () => {
    expect(dueLabel(at(0, 9), now)).toBe("Due now");
    expect(dueLabel(at(-1), now)).toBe("Overdue by 1 day");
    expect(dueLabel(at(-4), now)).toBe("Overdue by 4 days");
  });
});

describe("reviewLabel", () => {
  it("names the step and its gap", () => {
    expect(reviewLabel(2, 4, 3)).toBe("Review 2 of 4, 3 days after the last");
  });
});
