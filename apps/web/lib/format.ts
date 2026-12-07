/** Small display helpers shared by the report and settings pages. */
// ── model usage (report and settings) ───────────────────────────────────────
/** "₹0.42 ($0.0049)", or a note that local models cost nothing. */
export function formatCost(u: { cost_usd: number; cost_inr: number; cost_complete: boolean }): string {
  const unknown = u.cost_complete ? "" : " + unpriced calls";
  if (u.cost_usd === 0) return u.cost_complete ? "₹0 ($0): local models" : "unknown" + unknown;
  return "₹" + u.cost_inr.toFixed(2) + " ($" + u.cost_usd.toFixed(4) + ")" + unknown;
}

export const seconds = (ms: number | null) => (ms == null ? "—" : (ms / 1000).toFixed(1) + " s");
