import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";
import { expect, Page, test } from "@playwright/test";

/**
 * The public demo account (apps/api/seed_demo.py), as a visitor sees it: sign in, the dashboard
 * with the practice plan, the finished report and its PDF. Seeded into the e2e database with the
 * same script the deployed API runs on start, with no model involved (docs/DEPLOY.md).
 * With SCREENSHOTS=1 (npm run screenshots) it also saves the demo pages for slides.
 */
const ROOT = path.resolve(__dirname, "../../..");
const DEMO_EMAIL = "demo@example.com";
const DEMO_PASSWORD = "demo-pass-e2e";
const SHOTS = process.env.SCREENSHOTS === "1";

function python(): string {
  if (process.env.E2E_PYTHON) return process.env.E2E_PYTHON.replace(/"/g, "");
  const venv = [path.join(ROOT, ".venv", "Scripts", "python.exe"), path.join(ROOT, ".venv", "bin", "python")];
  return venv.find((p) => existsSync(p)) ?? "python";
}

function seedDemo() {
  const tmp = process.env.E2E_TMP!.replace(/\\/g, "/");
  execFileSync(python(), ["seed_demo.py", "--reset"], {
    cwd: path.join(ROOT, "apps", "api"),
    env: { ...process.env, DATABASE_URL: `sqlite+aiosqlite:///${tmp}/e2e.db`, STORAGE_DIR: `${tmp}/storage`,
           JWT_SECRET: "e2e-secret-" + "x".repeat(40), DEMO_EMAIL, DEMO_PASSWORD, REDIS_URL: "" },
    stdio: "inherit",
  });
}

async function shoot(page: Page, name: string) {
  if (!SHOTS) return;
  for (const [size, viewport] of Object.entries({ desktop: { width: 1440, height: 900 }, phone: { width: 375, height: 812 } })) {
    await page.setViewportSize(viewport);
    await page.waitForTimeout(350);
    await page.screenshot({ path: `screenshots/${name}-${size}.png`, fullPage: true });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}

test("demo account: dashboard, practice plan, report and PDF", async ({ page }) => {
  test.setTimeout(120_000);
  seedDemo();

  await page.goto("/login");
  await page.getByLabel("Email").fill(DEMO_EMAIL);
  await page.getByLabel("Password").fill(DEMO_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole("heading", { name: "Your progress" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Practice plan" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Practise this" }).first()).toBeVisible();
  await page.waitForTimeout(500);
  await shoot(page, "13-demo-dashboard");

  await page.getByRole("link", { name: "Report" }).first().click();
  await expect(page).toHaveURL(/\/report$/);
  await expect(page.getByTestId("overall-score")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Practise next" })).toBeVisible();
  await page.waitForTimeout(500);
  await shoot(page, "14-demo-report");

  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download PDF" }).click();
  const pdf = await download;
  expect(pdf.suggestedFilename()).toMatch(/\.pdf$/);
  const file = await pdf.path();
  expect(file).toBeTruthy();
});
