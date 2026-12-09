import { expect, Page, test } from "@playwright/test";

/**
 * Screenshots of every page at desktop (1440x900) and phone (375x812) sizes,
 * written to apps/web/screenshots/ for design review against DESIGN.md.
 * Also saves the call-room image shown on the landing page.
 *
 *   npm run screenshots
 *
 * Skipped in normal test runs.
 */
test.skip(process.env.SCREENSHOTS !== "1", "run with npm run screenshots");

const SIZES = { desktop: { width: 1440, height: 900 }, phone: { width: 375, height: 812 } } as const;
const RESUME = `# Ananya Rao
B.Tech Computer Science, 2026
## Experience
Backend intern, FinNest: cut a monthly report query from 4.2 s to 0.3 s with a composite index and query rewrite.
## Projects
Expense tracker API in FastAPI with PostgreSQL and Redis caching, used by 300 students.
## Skills
Python, FastAPI, PostgreSQL, Redis, Docker, Git`;
const JD = `Software Engineer – Backend (AI Platform)
Requirements: Python, REST APIs, SQL and database design, system design, Docker.
Nice to have: AWS. Good communication and ownership.`;
const ANSWER = "At FinNest the monthly report query took 4.2 seconds. I read the query plan, added a composite index on "
  + "account and month, rewrote a correlated subquery as a join, and it dropped to 0.3 seconds.";

async function shoot(page: Page, name: string, opts: { fullPage?: boolean } = {}) {
  for (const [size, viewport] of Object.entries(SIZES)) {
    await page.setViewportSize(viewport);
    await page.waitForTimeout(350);   // let layout settle after the resize
    await page.screenshot({ path: `screenshots/${name}-${size}.png`, fullPage: opts.fullPage ?? false });
  }
  await page.setViewportSize(SIZES.desktop);
}

test("screenshots of every page", async ({ page }) => {
  test.setTimeout(240_000);
  page.on("dialog", (d) => d.accept());
  await page.addInitScript(() => {
    // Quiet, predictable call room for the pictures.
    localStorage.setItem("ie_media_prefs", JSON.stringify({ bargeIn: false, captions: true, camOn: true }));
  });
  await page.setViewportSize(SIZES.desktop);

  await page.goto("/");
  await shoot(page, "01-landing", { fullPage: true });
  await page.goto("/login?mode=register");
  await shoot(page, "02-register");

  await page.getByLabel("Name").fill("Ananya Rao");
  await page.getByLabel("Email").fill(`shots-${Date.now()}@example.com`);
  await page.getByLabel("Password").fill("password123");
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/sessions\/new$/);
  await shoot(page, "03-new-interview-empty", { fullPage: true });
  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { name: "No interviews yet" })).toBeVisible();
  await shoot(page, "15-dashboard-empty", { fullPage: true });
  await page.goto("/sessions/new");

  for (const [kind, text] of [["resume", RESUME], ["jd", JD]] as const) {
    const picker = page.getByTestId(`doc-picker-${kind}`);
    await picker.getByRole("button", { name: "Paste text" }).click();
    await picker.getByRole("textbox").fill(text);
    await picker.getByRole("button", { name: "Save" }).click();
    await expect(picker).toHaveAttribute("data-status", "ready");
  }
  await shoot(page, "04-new-interview-documents", { fullPage: true });
  const next = page.getByRole("button", { name: "Continue" });
  if (await next.count()) await next.click();
  await page.getByLabel("Role title").fill("Software Engineer – Backend (AI Platform)");
  await page.getByLabel("Number of questions").selectOption("4");
  await page.getByRole("radio", { name: /Panel/ }).check();
  await shoot(page, "05-new-interview-round", { fullPage: true });
  await page.getByRole("button", { name: "Start interview" }).click();

  await expect(page).toHaveURL(/\/join$/);
  await page.getByTestId("test-mic").click();
  await page.waitForTimeout(800);
  await shoot(page, "06-join");
  await page.getByTestId("join-button").click();

  await expect(page).toHaveURL(/\/live$/);
  await expect(page.getByTestId("camera-status")).toHaveText("Camera feedback on", { timeout: 60_000 });
  await page.waitForTimeout(500);
  await shoot(page, "07-call");
  await page.setViewportSize(SIZES.desktop);
  await page.screenshot({ path: "public/landing/call-room.png" });   // the landing page's picture

  // Answer once by typing, to show the transcript caption, then open the panel and the sheet.
  const question = page.getByTestId("question");
  let turn = await question.getAttribute("data-turn");
  await page.getByTestId("type-toggle").click();
  await page.getByPlaceholder("Type your answer…").fill(ANSWER);
  await page.getByRole("button", { name: "Send answer" }).click();
  await expect.poll(async () => question.getAttribute("data-turn", { timeout: 1000 }).catch(() => turn)).not.toBe(turn);
  await page.getByRole("button", { name: "Questions, notes and options" }).click();
  await shoot(page, "08-call-side-panel");
  await page.getByRole("button", { name: "Questions, notes and options" }).click();
  await page.getByTestId("type-toggle").click();
  await page.getByPlaceholder("Type your answer…").fill(ANSWER);
  await shoot(page, "09-call-typing");

  const onReport = () => /\/report$/.test(new URL(page.url()).pathname);
  for (let i = 0; i < 8 && !onReport(); i++) {
    turn = await question.getAttribute("data-turn", { timeout: 2000 }).catch(() => turn);
    if (!(await page.getByPlaceholder("Type your answer…").count())) await page.getByTestId("type-toggle").click();
    await page.getByPlaceholder("Type your answer…").fill(ANSWER);
    await page.getByRole("button", { name: "Send answer" }).click();
    await expect.poll(async () => onReport() || (await question.getAttribute("data-turn", { timeout: 1000 }).catch(() => turn)) !== turn,
                      { timeout: 30_000 }).toBe(true);
  }
  await expect(page.getByTestId("overall-score")).toBeVisible({ timeout: 60_000 });
  await page.waitForTimeout(500);
  await shoot(page, "10-report", { fullPage: true });

  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { name: "Your progress" })).toBeVisible();
  await page.waitForTimeout(500);
  await shoot(page, "11-dashboard", { fullPage: true });
  await page.goto("/settings");
  await page.waitForTimeout(500);
  await shoot(page, "12-settings", { fullPage: true });

  // The coding round (CODING_ROUND=1 in playwright.config.ts): the problem, then the result and review.
  await page.goto("/sessions/new");
  await page.getByRole("button", { name: /practise a coding problem/ }).click();
  await page.getByLabel("Difficulty").selectOption("easy");
  await page.getByRole("button", { name: "Start coding round" }).click();
  await expect(page.getByRole("timer")).toBeVisible();
  await page.getByRole("button", { name: "Run examples" }).click();
  await expect(page.getByRole("region", { name: "Run result" })).toBeVisible();
  await shoot(page, "16-coding", { fullPage: true });
  await page.getByRole("button", { name: "Submit" }).click();
  await expect(page.getByRole("region", { name: "Result" }).getByText("Coding score")).toBeVisible({ timeout: 30_000 });
  await shoot(page, "17-coding-result", { fullPage: true });

  // An error state: a report that does not exist.
  await page.goto("/sessions/00000000-0000-0000-0000-000000000000/report");
  await expect(page.getByRole("heading", { name: "This report could not be opened" })).toBeVisible();
  await shoot(page, "18-report-error");
});
