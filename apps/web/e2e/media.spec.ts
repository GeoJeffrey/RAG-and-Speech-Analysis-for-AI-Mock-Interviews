import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import path from "node:path";
import { Browser, BrowserContext, expect, Page, test } from "@playwright/test";

/**
 * Screen recordings for the README GIFs (docs/media/), made on the fake model, the demo seed and
 * Chrome's fake camera (a test pattern, no faces). Each test records one video and notes where the
 * clip starts and ends; scripts/media.mjs runs this file and turns the clips into GIFs with ffmpeg.
 *
 *   npm run media
 *
 * Skipped in normal test runs.
 */
test.skip(process.env.MEDIA !== "1", "run with npm run media");

const ROOT = path.resolve(__dirname, "../../..");
const OUT = path.join(__dirname, "..", "test-results", "media");
const SIZE = { width: 1280, height: 800 };
const DEMO_EMAIL = "demo@example.com";
const DEMO_PASSWORD = "demo-pass-e2e";

const RESUME = `# Ananya Rao
B.Tech Computer Science, 2026
## Experience
Backend intern, FinNest: cut a monthly report query from 4.2 s to 0.3 s with a composite index and query rewrite.
## Projects
Expense tracker API in FastAPI with PostgreSQL and Redis caching, used by 300 students.
## Skills
Python, FastAPI, PostgreSQL, Redis, Docker, Git`;
const JD = `Software Engineer, Backend (AI Platform)
Requirements: Python, REST APIs, SQL and database design, system design, Docker.
Nice to have: AWS. Good communication and ownership.`;
const ANSWER = "At FinNest the monthly report query took 4.2 seconds. I read the query plan, added a composite index on "
  + "account and month, rewrote a correlated subquery as a join, and it dropped to 0.3 seconds.";

// A correct answer for each easy problem, so the coding clip ends on passing tests.
const SOLUTIONS: Record<string, string> = {
  "Two Sum": "def two_sum(nums, target):\n    seen = {}\n    for i, n in enumerate(nums):\n        if target - n in seen:\n            return [seen[target - n], i]\n        seen[n] = i",
  "Binary Search": "def search(nums, target):\n    lo, hi = 0, len(nums) - 1\n    while lo <= hi:\n        mid = (lo + hi) // 2\n        if nums[mid] == target:\n            return mid\n        if nums[mid] < target:\n            lo = mid + 1\n        else:\n            hi = mid - 1\n    return -1",
  "Best Day to Sell": "def max_profit(prices):\n    best, low = 0, float(\"inf\")\n    for p in prices:\n        low = min(low, p)\n        best = max(best, p - low)\n    return best",
  "Reverse Words": "def reverse_words(s):\n    return \" \".join(reversed(s.split()))",
  "Valid Brackets": "def is_valid(s):\n    pairs = {\")\": \"(\", \"]\": \"[\", \"}\": \"{\"}\n    stack = []\n    for c in s:\n        if c in pairs:\n            if not stack or stack.pop() != pairs[c]:\n                return False\n        else:\n            stack.append(c)\n    return not stack",
};

/** One recorded clip: a fresh context with video on, and the start and end of the part to keep. */
async function clip(browser: Browser, name: string, body: (page: Page, mark: (at: "start" | "end") => void) => Promise<void>) {
  mkdirSync(OUT, { recursive: true });
  const context: BrowserContext = await browser.newContext({
    viewport: SIZE, recordVideo: { dir: OUT, size: SIZE }, permissions: ["microphone", "camera"],
  });
  const page = await context.newPage();
  page.on("dialog", (d) => d.accept());
  await page.addInitScript(() => {
    localStorage.setItem("ie_media_prefs", JSON.stringify({ bargeIn: false, captions: true, camOn: true }));
  });
  const t0 = Date.now();
  const marks: Record<string, number> = {};
  await body(page, (at) => { marks[at] = (Date.now() - t0) / 1000; });
  const video = page.video()!;
  await context.close();
  renameSync(await video.path(), path.join(OUT, `${name}.webm`));
  const trims = path.join(OUT, "trims.json");
  const all = existsSync(trims) ? JSON.parse(readFileSync(trims, "utf-8")) : {};
  all[name] = marks;
  writeFileSync(trims, JSON.stringify(all, null, 2));
}

/** One short smooth scroll, then a pause to read: few moving frames keep the GIF small. */
async function glide(page: Page, to: number | string, hold = 1800) {
  await page.evaluate((target) => {
    if (typeof target === "number") window.scrollBy({ top: target, behavior: "smooth" });
    else document.querySelector(target)?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, to);
  await page.waitForTimeout(700 + hold);
}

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

async function register(page: Page, name: string) {
  await page.goto("/login?mode=register");
  await page.getByLabel("Name").fill(name);
  await page.getByLabel("Email").fill(`media-${Date.now()}@example.com`);
  await page.getByLabel("Password").fill("password123");
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/sessions\/new$/);
}

async function signInDemo(page: Page) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(DEMO_EMAIL);
  await page.getByLabel("Password").fill(DEMO_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
}

test.describe.configure({ mode: "serial" });

test("hero: pre-join, then a question answered in the call room", async ({ browser }) => {
  test.setTimeout(180_000);
  await clip(browser, "hero", async (page, mark) => {
    await register(page, "Ananya Rao");
    for (const [kind, text] of [["resume", RESUME], ["jd", JD]] as const) {
      const picker = page.getByTestId(`doc-picker-${kind}`);
      await picker.getByRole("button", { name: "Paste text" }).click();
      await picker.getByRole("textbox").fill(text);
      await picker.getByRole("button", { name: "Save" }).click();
      await expect(picker).toHaveAttribute("data-status", "ready");
    }
    const next = page.getByRole("button", { name: "Continue" });
    if (await next.count()) await next.click();
    await page.getByLabel("Role title").fill("Software Engineer, Backend (AI Platform)");
    await page.getByLabel("Number of questions").selectOption("4");
    await page.getByRole("radio", { name: /Panel/ }).check();
    await page.getByRole("button", { name: "Start interview" }).click();
    await expect(page).toHaveURL(/\/join$/);
    await page.waitForTimeout(600);

    mark("start");
    await page.getByTestId("test-mic").click();
    await page.waitForTimeout(1800);
    await page.getByTestId("join-button").click();
    await expect(page).toHaveURL(/\/live$/);
    await expect(page.getByTestId("camera-status")).toHaveText("Camera feedback on", { timeout: 60_000 });
    await page.waitForTimeout(2500);

    const question = page.getByTestId("question");
    const turn = await question.getAttribute("data-turn");
    await page.getByTestId("type-toggle").click();
    await page.getByPlaceholder("Type your answer…").pressSequentially(ANSWER.slice(0, 92), { delay: 18 });
    await page.getByPlaceholder("Type your answer…").fill(ANSWER);
    await page.waitForTimeout(500);
    await page.getByRole("button", { name: "Send answer" }).click();
    await expect.poll(async () => question.getAttribute("data-turn", { timeout: 1000 }).catch(() => turn)).not.toBe(turn);
    await page.waitForTimeout(2500);
    mark("end");
  });
});

test("report: the tape strip, then the marked-up answers", async ({ browser }) => {
  test.setTimeout(120_000);
  seedDemo();
  await clip(browser, "report", async (page, mark) => {
    await signInDemo(page);
    const href = await page.getByRole("link", { name: "Report" }).first().getAttribute("href");
    mark("start");
    await page.goto(href!);
    await expect(page.getByTestId("overall-score")).toBeVisible();
    await page.waitForTimeout(2400);   // the tape marks are laid
    await glide(page, 560, 2200);
    await page.getByRole("heading", { name: "Question by question" }).evaluate((h) => h.setAttribute("data-media", "qbq"));
    await glide(page, "[data-media=qbq]", 2600);
    await glide(page, 420, 2200);
    mark("end");
  });
});

test("dashboard: progress, skills and the practice plan", async ({ browser }) => {
  test.setTimeout(120_000);
  seedDemo();
  await clip(browser, "dashboard", async (page, mark) => {
    await signInDemo(page);
    await page.goto("/settings");
    mark("start");
    await page.goto("/dashboard");
    await expect(page.getByRole("heading", { name: "Your progress" })).toBeVisible();
    await page.waitForTimeout(2200);
    await glide(page, 520, 2000);
    await page.getByRole("heading", { name: "Practice plan" }).evaluate((h) => h.setAttribute("data-media", "plan"));
    await glide(page, "[data-media=plan]", 800);
    await page.getByRole("button", { name: "Practise this" }).first().hover();
    await page.waitForTimeout(2000);
    mark("end");
  });
});

test("coding: write a solution, run it, submit and read the review", async ({ browser }) => {
  test.setTimeout(180_000);
  await clip(browser, "coding", async (page, mark) => {
    await register(page, "Coder");
    await page.getByRole("button", { name: /practise a coding problem/ }).click();
    await page.getByLabel("Difficulty").selectOption("easy");
    await page.getByRole("button", { name: "Start coding round" }).click();
    await expect(page.getByRole("timer")).toBeVisible();
    const title = (await page.getByRole("heading", { level: 1 }).innerText()).trim();
    const solution = SOLUTIONS[title];
    expect(solution, `no solution for "${title}"`).toBeTruthy();
    await page.waitForTimeout(600);

    mark("start");
    await page.waitForTimeout(1500);
    const editor = page.getByTestId("code-editor").locator(".cm-content");
    await editor.click();
    await page.keyboard.press("Control+A");
    await page.keyboard.press("Delete");
    for (const line of solution.split("\n")) {   // inserted a line at a time: no auto-indent or auto-close
      await page.keyboard.insertText(line + "\n");
      await page.waitForTimeout(170);
    }
    await page.getByRole("button", { name: "Run examples" }).click();
    await expect(page.getByRole("region", { name: "Run result" })).toContainText("tests passed");
    await page.waitForTimeout(1500);
    await page.getByRole("button", { name: "Submit" }).click();
    const result = page.getByRole("region", { name: "Result" });
    await expect(result.getByText("Coding score")).toBeVisible({ timeout: 30_000 });
    await result.evaluate((r) => r.setAttribute("data-media", "result"));
    await glide(page, "[data-media=result]", 2400);
    await glide(page, 420, 2000);
    mark("end");
  });
});
