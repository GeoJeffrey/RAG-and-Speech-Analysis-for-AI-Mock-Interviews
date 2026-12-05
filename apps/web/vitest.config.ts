import { defineConfig } from "vitest/config";

// Unit tests for the pure browser-side logic in lib/ (no DOM needed).
// The Playwright browser test in e2e/ is run separately with `npm run e2e`.
export default defineConfig({
  test: { include: ["lib/**/*.test.ts"], environment: "node" },
});
