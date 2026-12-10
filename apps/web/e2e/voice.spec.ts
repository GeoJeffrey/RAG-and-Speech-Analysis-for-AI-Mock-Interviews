import { expect, Page, test } from "@playwright/test";

/**
 * The interviewer's voice, in every round type.
 *
 * The voice is the browser's speech engine (speechSynthesis), which cannot run on a CI machine, so
 * these tests replace it with a recording engine that behaves like a real one (start and end events).
 * They prove the app asks the engine to speak every question and the acknowledgement and transition
 * after an answer, that Test sound works on the join screen, and that an engine failure is shown on
 * screen instead of being silent. What the human ear hears is checked by hand (docs/STUDY_RUN_SHEET).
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

const FAKE_ENGINE = (failWith: string | null) => `
  window.__spoken = [];
  window.__cancels = 0;
  window.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; this.voice = null; } };
  const engine = {
    paused: false, speaking: false,
    getVoices: () => [], resume() {}, pause() {},
    cancel() { window.__cancels++; },
    speak(u) {
      window.__spoken.push(u.text);
      const fail = ${JSON.stringify(failWith)} && u.text.trim();   // every real utterance fails (the silent unlock on Join is not one); a retry cannot help
      setTimeout(() => {
        if (fail) { u.onerror && u.onerror({ error: ${JSON.stringify(failWith)} }); return; }
        u.onstart && u.onstart({});
        setTimeout(() => u.onend && u.onend({}), 150);
      }, 20);
    },
  };
  Object.defineProperty(window, "speechSynthesis", { value: engine, configurable: true });
`;

async function startInterview(page: Page, round: "hr" | "technical" | "mixed" | "panel") {
  await page.goto("/");
  await page.getByRole("link", { name: "Create an account" }).click();
  await page.getByLabel("Name").fill("Voice Tester");
  await page.getByLabel("Email").fill(`voice-${Date.now()}-${Math.floor(Math.random() * 1e6)}@example.com`);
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
  await page.locator(`input[name="round"][value="${round}"]`).check();   // by value: "HR" also appears in the panel's text
  if (await page.getByTestId("include-coding").count()) await page.getByTestId("include-coding").uncheck();   // coding: e2e/coding-in-interview.spec.ts
  await page.getByRole("button", { name: "Start interview" }).click();
  await expect(page).toHaveURL(/\/sessions\/[^/]+\/join$/);
}

for (const [name, round] of [["HR", "hr"], ["technical", "technical"], ["mixed", "mixed"], ["panel", "panel"]] as const) {
  test(`the interviewer speaks every question, the acknowledgement and the transition: ${name} round`, async ({ page }) => {
    await page.addInitScript(FAKE_ENGINE(null));
    await startInterview(page, round);

    // Join screen: Test sound plays the interviewer voice and says it worked.
    await page.getByTestId("test-sound").click();
    await expect.poll(() => page.evaluate(() => (window as any).__spoken.length)).toBeGreaterThan(0);
    await expect(page.getByTestId("sound-result")).toContainText("If you heard the interviewer");
    await page.getByTestId("join-button").click();

    // The room speaks the first question as soon as it opens.
    await expect(page).toHaveURL(/\/sessions\/[^/]+\/live$/);
    await expect(page.getByTestId("connection")).toHaveText("Live");
    const first = (await page.getByTestId("question").first().textContent())!.trim();
    const norm = (s: string) => s.replace(/\s+/g, " ").trim();   // the speaker reads a question sentence by sentence
    await expect.poll(async () => norm((await page.evaluate(() => (window as any).__spoken as string[])).join(" "))).toContain(norm(first));
    await expect(page.getByTestId("voice-problem")).toHaveCount(0);
    // The whole question is on screen (nothing is clipped), in the caption and in the side panel.
    await page.getByRole("button", { name: "Questions, notes and options" }).click();
    await expect(page.getByTestId("current-question")).toContainText(first);
    await page.getByRole("button", { name: "Questions, notes and options" }).click();

    // After an answer: acknowledgement, transition and the next question are all spoken and captioned.
    const before = await page.evaluate(() => (window as any).__spoken.length);
    const firstTurn = await page.getByTestId("question").first().getAttribute("data-turn");
    await page.getByTestId("type-toggle").click();
    await page.getByPlaceholder("Type your answer…").fill(ANSWER);
    await page.getByRole("button", { name: "Send answer" }).click();
    await expect.poll(async () => (await page.evaluate((n) => ((window as any).__spoken as string[]).slice(n).join(" "), before)),
                      { timeout: 30_000 }).toMatch(/Let's (move on to|talk about) |a little more about that/);
    // The next question's turn event arrives after its words start streaming: wait for it before reading it.
    await expect(page.getByTestId("question").first()).not.toHaveAttribute("data-turn", firstTurn ?? "");
    const nextQuestion = (await page.getByTestId("question").first().textContent())!.trim();
    await expect.poll(() => page.evaluate((n) => (window as any).__spoken.length - n, before)).toBeGreaterThanOrEqual(3);
    const said = (await page.evaluate(() => (window as any).__spoken as string[])).slice(before).join(" ");
    expect(said).toMatch(/Let's (move on to|talk about) |a little more about that/);
    expect(said).toContain(nextQuestion.split(/\s+/).slice(-6).join(" "));
    await expect(page.getByTestId("voice-problem")).toHaveCount(0);
    // Once the voice reaches the next question, the caption shows only that question.
    await expect(page.getByTestId("saying")).toHaveCount(0, { timeout: 15_000 });
    await expect(page.getByTestId("captions")).not.toContainText(/Let's (move on to|talk about) /);
  });
}

test("a long caption is never clipped at the top: it scrolls and stays on the latest line", async ({ page }) => {
  await page.setViewportSize({ width: 1000, height: 560 });
  await page.addInitScript(FAKE_ENGINE(null));
  await startInterview(page, "hr");
  await page.getByTestId("join-button").click();
  await expect(page.getByTestId("connection")).toHaveText("Live");
  const geometry = await page.evaluate(() => {
    const box = document.querySelector('[data-testid="captions"]') as HTMLElement;
    const line = box.querySelector(".caption-line") as HTMLElement;
    line.textContent = Array.from({ length: 40 }, (_, i) => `Sentence number ${i + 1} of a very long interviewer message.`).join(" ");
    box.scrollTop = 0;
    const first = box.firstElementChild!.getBoundingClientRect().top - box.getBoundingClientRect().top;
    return { overflow: box.scrollHeight > box.clientHeight, first };
  });
  expect(geometry.overflow).toBe(true);
  expect(geometry.first).toBeGreaterThanOrEqual(-1);   // scrolled to the top, the first line is fully inside the box
});

test("a failing speech engine is shown on screen, not silent", async ({ page }) => {
  await page.addInitScript(FAKE_ENGINE("network"));
  await startInterview(page, "technical");
  await page.getByTestId("join-button").click();
  await expect(page).toHaveURL(/\/sessions\/[^/]+\/live$/);
  await expect(page.getByTestId("voice-problem")).toContainText(/network voice could not load/i);
});
