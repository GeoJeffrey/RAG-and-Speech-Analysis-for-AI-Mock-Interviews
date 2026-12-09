import { expect, test } from "@playwright/test";

/**
 * Spoken answers with a real recording: Chromium's fake microphone plays
 * e2e/fixtures/spoken-answer.wav, the page records it from the shared stream,
 * streams it over the live socket and the server transcribes it with Whisper.
 */
const RESUME = `# Asha Kumar
## Skills
Python, FastAPI, PostgreSQL, Docker, React
## Experience
Built a REST API in FastAPI serving 5,000 users; added caching that cut latency by 40%.`;
const JD = `Backend Engineer
Requirements: Python, REST APIs, SQL, system design.
Good communication.`;

test("pre-join screen, then a spoken answer is transcribed and answered", async ({ page }) => {
  test.setTimeout(240_000);   // a cold runner downloads the Whisper models during this test
  page.on("dialog", (dialog) => dialog.accept());
  // Barge-in off: the fake microphone talks all the time, which would cut the interviewer off.
  await page.addInitScript(() => localStorage.setItem("ie_media_prefs", JSON.stringify({ bargeIn: false })));

  await page.goto("/login?mode=register");
  await page.getByLabel("Email").fill(`spoken-${Date.now()}@example.com`);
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
  await expect(page.getByTestId("doc-picker-jd")).toHaveAttribute("data-status", "ready");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Number of questions").selectOption("4");
  if (await page.getByTestId("include-coding").count()) await page.getByTestId("include-coding").uncheck();   // coding: e2e/coding-in-interview.spec.ts
  await page.getByRole("button", { name: "Start interview" }).click();

  // ── pre-join: devices listed, mic level moves once audio is enabled by a click ──
  await expect(page).toHaveURL(/\/join$/);
  await expect(page.getByTestId("preview")).toBeVisible();
  await expect(page.getByTestId("mic-select").locator("option")).not.toHaveCount(1);   // the fake mic is listed
  await page.getByTestId("test-mic").click();
  await expect.poll(async () => Number(await page.getByTestId("mic-level").getAttribute("data-level")),
                    { timeout: 15_000 }).toBeGreaterThan(0);
  await page.getByTestId("join-button").click();

  // ── in the call: record the spoken answer and send it ──────────────────────
  await expect(page).toHaveURL(/\/live$/);
  await expect(page.getByTestId("connection")).toHaveText("Live");
  const question = page.getByTestId("question");
  const firstTurn = await question.getAttribute("data-turn");
  await page.getByRole("button", { name: "Start answering" }).click();
  // Live captions: the server transcribes the answer while it is spoken (the first
  // pass waits for the caption model to load, which takes longer on a cold CI runner).
  await expect(page.getByTestId("live-caption")).toBeVisible({ timeout: 90_000 });
  await expect(page.getByTestId("speaker")).toHaveText("You");
  await page.waitForTimeout(1_000);
  await page.getByRole("button", { name: "Stop and send" }).click();

  // Whisper hears the recording; the next question follows and the answer appears in the history.
  await expect.poll(async () => question.getAttribute("data-turn", { timeout: 1000 }).catch(() => firstTurn),
                    { timeout: 90_000 }).not.toBe(firstTurn);
  await expect(page.getByText(/FastAPI|fast API|thousand|5,000|caching/i).first()).toBeVisible();

  // A too-short recording is refused in the browser and nothing is sent.
  const secondTurn = await question.getAttribute("data-turn");
  await page.getByRole("button", { name: "Start answering" }).click();
  await page.getByRole("button", { name: "Stop and send" }).click();
  await expect(page.getByText(/too short to be an answer|Nothing was recorded/)).toBeVisible();
  expect(await question.getAttribute("data-turn")).toBe(secondTurn);

  await page.getByRole("button", { name: "Leave the interview" }).click();
  await page.getByRole("button", { name: "Leave and see my report" }).click();
  await expect(page).toHaveURL(/\/report$/);
});
