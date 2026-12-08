// npm run screenshots: every page at 1440x900 and 390x844 into screenshots/ (see e2e/screenshots.spec.ts),
// plus the demo account's dashboard and report (e2e/demo.spec.ts).
import { spawnSync } from "node:child_process";

const result = spawnSync("npx", ["playwright", "test", "e2e/screenshots.spec.ts", "e2e/demo.spec.ts", "--project=chromium", "--reporter=list"], {
  stdio: "inherit", shell: true, env: { ...process.env, SCREENSHOTS: "1" },
});
process.exit(result.status ?? 1);
