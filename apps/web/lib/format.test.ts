import { describe, expect, it } from "vitest";
import { formatCost, seconds } from "./format";

describe("formatCost", () => {
  it("shows rupees and dollars, and says when only local models were used", () => {
    expect(formatCost({ cost_usd: 0.0049, cost_inr: 0.4165, cost_complete: true })).toBe("₹0.42 ($0.0049)");
    expect(formatCost({ cost_usd: 0, cost_inr: 0, cost_complete: true })).toBe("₹0 ($0): local models");
    expect(formatCost({ cost_usd: 0.01, cost_inr: 0.85, cost_complete: false })).toBe("₹0.85 ($0.0100) + unpriced calls");
  });

  it("formats latency in seconds", () => {
    expect(seconds(2345)).toBe("2.3 s");
    expect(seconds(null)).toBe("—");
  });
});
