import { expect, Page, test } from "@playwright/test";

/**
 * A technical interview with the coding question in it: two spoken questions, then the interviewer puts a
 * problem on the screen (intro spoken), the candidate asks a question, gets a hint, runs the examples, and
 * the server's clock runs out (CODING_TIME_LIMIT_S=8 in playwright.config.ts). The interviewer says "Time's up",
 * the code is tested in the sandbox, the review is spoken, its follow-up is answered, and the next question arrives.
 */
const RESUME = `# Asha Kumar
## Skills
Python, FastAPI, PostgreSQL, Docker, React
## Experience
Built a REST API in FastAPI serving 5,000 users; added caching that cut latency by 40%.`;
const JD = `Backend Engineer
Requirements: Python, REST APIs, SQL, system design.
Good communication.`;
const ANSWER = "I built a FastAPI service for 5,000 users, profiled slow endpoints and cut latency by 40 percent with Redis caching.";

const FAKE_ENGINE = `
  window.__spoken = [];
  window.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; this.voice = null; } };
  Object.defineProperty(window, "speechSynthesis", { configurable: true, value: {
    paused: false, speaking: false, getVoices: () => [], resume() {}, pause() {}, cancel() {},
    speak(u) { window.__spoken.push(u.text); setTimeout(() => { u.onstart && u.onstart({}); setTimeout(() => u.onend && u.onend({}), 100); }, 10); },
  } });
`;

async function answer(page: Page) {
  await expect(page.getByRole("button", { name: "Start answering" })).toBeEnabled({ timeout: 30_000 });   // the last reply has finished
  await page.getByTestId("type-toggle").click();
  await page.getByPlaceholder("Type your answer…").fill(ANSWER);
  await page.getByRole("button", { name: "Send answer" }).click();
}

test("technical interview: the coding question times out, is reviewed, and the next question follows", async ({ page }) => {
  test.setTimeout(150_000);
  await page.addInitScript(FAKE_ENGINE);
  await page.goto("/login?mode=register");
  await page.getByLabel("Name").fill("Coder");
  await page.getByLabel("Email").fill(`cii-${Date.now()}@example.com`);
  await page.getByLabel("Password").fill("password123");
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/sessions\/new$/);
  for (const [kind, text] of [["resume", RESUME], ["jd", JD]] as const) {
    const picker = page.getByTestId(`doc-picker-${kind}`);
    await picker.getByRole("button", { name: "Paste text" }).click();
    await picker.getByRole("textbox").fill(text);
    await picker.getByRole("button", { name: "Save" }).click();
  }
  await expect(page.getByTestId("doc-picker-resume")).toHaveAttribute("data-status", "ready");
  await expect(page.getByTestId("doc-picker-jd")).toHaveAttribute("data-status", "ready");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Number of questions").selectOption("4");

  // The checkbox is there for technical, mixed and panel rounds, on by default, and not for HR.
  await page.locator('input[name="round"][value="hr"]').check();
  await expect(page.getByTestId("include-coding")).toHaveCount(0);
  await page.locator('input[name="round"][value="technical"]').check();
  await expect(page.getByTestId("include-coding")).toBeChecked();
  await page.getByRole("button", { name: "Start interview" }).click();
  await expect(page).toHaveURL(/\/sessions\/[^/]+\/join$/);
  await page.getByTestId("join-button").click();
  await expect(page.getByTestId("connection")).toHaveText("Live");

  await answer(page);
  await expect(page.getByTestId("question").first()).not.toHaveText("");
  await expect.poll(() => page.evaluate(() => (window as any).__spoken.length)).toBeGreaterThan(2);
  await answer(page);   // the second answer: the coding question comes in

  const panel = page.getByTestId("coding-panel");
  await expect(panel).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("coding-statement")).not.toHaveText("");
  await expect(page.getByTestId("coding-clock")).toBeVisible();
  await expect(page.getByTestId("coding-sandbox")).toContainText(/Docker|limited local process/);
  const said = () => page.evaluate(() => ((window as any).__spoken as string[]).join(" "));
  await expect.poll(said).toContain("Let's do a short coding problem.");
  await expect(page.getByTestId("tile-interviewer")).toBeVisible();    // the interviewer stays on screen, as a strip

  await page.getByTestId("coding-ask").fill("Can the input be empty?");
  await page.getByTestId("coding-ask").press("Enter");
  await expect.poll(said).toContain("The input is a list of integers");
  await page.getByTestId("coding-hint").click();
  await expect(page.getByTestId("coding-hint")).toContainText("1 of 2 used");

  // Nobody presses "I'm done": the server clock ends it.
  await expect.poll(said, { timeout: 40_000 }).toContain("Time's up, let's look at what you have.");
  await expect(page.getByTestId("coding-final")).toContainText("tests pass", { timeout: 40_000 });
  const followup = page.getByTestId("coding-followup");
  await expect(followup).toBeVisible({ timeout: 40_000 });
  await page.getByTestId("type-toggle").click();
  await page.getByPlaceholder("Type your answer…").fill("I would read it in chunks.");
  await page.getByRole("button", { name: "Send answer" }).click();

  // Back to a spoken question.
  await expect(panel).toHaveCount(0, { timeout: 40_000 });
  await expect.poll(said).toContain("Thanks. Let's move on.");
  await expect(page.getByTestId("question").first()).not.toHaveText("");
  await expect(page.getByTestId("voice-problem")).toHaveCount(0);

  // Each interviewer line is its own message: spoken separately, with spaces, never glued ("left.Thanks").
  const spoken = await page.evaluate(() => (window as any).__spoken as string[]);
  expect(spoken).toContain("Time's up, let's look at what you have.");
  expect(spoken.some((s) => s.startsWith("Thanks."))).toBe(true);
  expect(spoken.join(" ")).not.toMatch(/[a-z)][.!?][A-Z]/);
  // The review's markdown (`stack`, **one**) is neither spoken nor shown; the words stay.
  expect(spoken.join(" ")).toContain("stack");
  expect(spoken.join(" ")).not.toMatch(/[`*]/);
  // When the next question starts, the caption shows only that question; earlier lines are in the side panel.
  await expect(page.getByTestId("saying")).toHaveCount(0, { timeout: 15_000 });
  await expect(page.getByTestId("captions")).not.toContainText("Let's move on");
  await expect(page.getByTestId("captions")).not.toContainText("`");
  // The coding stage is over: no coding status message stays on screen.
  await expect(page.getByTestId("status")).not.toContainText("There is no open coding question.");
  await page.getByRole("button", { name: "Questions, notes and options" }).click();
  const log = page.getByTestId("said-log").locator("li");
  await expect(log.filter({ hasText: /^Time's up, let's look at what you have\.$/ })).toHaveCount(1);
  await expect(log.filter({ hasText: /^Thanks\. Let's move on\./ })).toHaveCount(1);
  expect((await log.allTextContents()).join(" ")).not.toMatch(/[`*]/);
  await page.getByRole("button", { name: "Questions, notes and options" }).click();

  // Leave: the report has the coding section, with its own score.
  await page.getByRole("button", { name: "Leave the interview" }).click();
  await page.getByRole("button", { name: "Leave and see my report" }).click();
  await expect(page).toHaveURL(/\/report$/, { timeout: 60_000 });
  const section = page.getByTestId("coding-report");
  await expect(section).toBeVisible({ timeout: 60_000 });
  await expect(section.getByTestId("coding-tests")).toContainText("of");
  await expect(section).toContainText("Hints used");
  await expect(section.getByTestId("coding-code")).toBeHidden();   // inside a closed <details>, not shown until opened
});
