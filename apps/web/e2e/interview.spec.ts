import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";

const RESUME = `# Asha Kumar
## Skills
Python, FastAPI, PostgreSQL, Docker, React
## Experience
Built a REST API in FastAPI serving 5,000 users; added caching that cut latency by 40%.`;

const JD = `Backend Engineer
Requirements: Python, REST APIs, SQL, system design.
Nice to have: AWS.
Good communication.`;

const ANSWER =
  "In my last internship I built a FastAPI service for 5,000 users. I profiled slow endpoints, " +
  "added Redis caching and cut latency by 40 percent, then wrote tests for it.";

test("a full interview from sign-up to report, then account deletion", async ({ page }) => {
  // The settings page asks for confirmation before deleting the account.
  page.on("dialog", (dialog) => dialog.accept());

  // ── register ──────────────────────────────────────────────────────────────
  await page.goto("/");
  await page.getByRole("link", { name: "Create an account" }).click();
  await expect(page.getByRole("heading", { name: "Create your account" })).toBeVisible();
  await page.getByLabel("Name").fill("E2E Tester");
  await page.getByLabel("Email").fill(`e2e-${Date.now()}@example.com`);
  await page.getByLabel("Password").fill("password123");
  await page.getByRole("checkbox").check();
  // No GOOGLE_CLIENT_ID on the test server: only email sign-up is offered.
  await expect(page.getByText("Tick the data notice above to continue with Google.")).toHaveCount(0);
  await expect(page.getByTestId("google-button")).toHaveCount(0);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/sessions\/new$/);

  // ── new interview: paste a resume and a job description ───────────────────
  await expect(page.getByRole("heading", { name: "New interview" })).toBeVisible();
  for (const [kind, text] of [["resume", RESUME], ["jd", JD]] as const) {
    const picker = page.getByTestId(`doc-picker-${kind}`);
    await picker.getByRole("button", { name: "Paste text" }).click();
    await picker.getByRole("textbox").fill(text);
    await picker.getByRole("button", { name: "Save" }).click();
  }
  // Both documents are parsed and embedded before an interview can start.
  await expect(page.getByTestId("doc-picker-resume")).toHaveAttribute("data-status", "ready");
  await expect(page.getByTestId("doc-picker-jd")).toHaveAttribute("data-status", "ready");

  await page.getByRole("button", { name: "Continue" }).click();   // step 2: the round
  await page.getByLabel("Role title").fill("Backend Engineer");
  await page.getByLabel("Number of questions").selectOption("4");
  await page.getByRole("radio", { name: /Panel/ }).check();
  if (await page.getByTestId("include-coding").count()) await page.getByTestId("include-coding").uncheck();   // coding: e2e/coding-in-interview.spec.ts
  await page.getByRole("button", { name: "Start interview" }).click();

  // ── join screen: devices are opened once and checked before entering ──────
  await expect(page).toHaveURL(/\/sessions\/[^/]+\/join$/);
  await expect(page.getByTestId("preview")).toBeVisible();
  await expect(page.getByTestId("join-button")).toBeEnabled();
  await expect(page.getByTestId("mic-problem")).toHaveCount(0);
  await expect(page.getByTestId("cam-problem")).toHaveCount(0);
  await page.getByTestId("join-button").click();

  // ── live interview: answer by typing until the report opens ───────────────
  await expect(page).toHaveURL(/\/sessions\/[^/]+\/live$/);
  // Answers go over the live WebSocket; replies stream back as text and speech.
  await expect(page.getByTestId("connection")).toHaveText("Live");
  // The camera (Chromium's fake one here) was turned on at the join screen; MediaPipe reads the
  // shared stream in the page and only numbers are sent.
  await expect(page.getByTestId("camera-status")).toHaveText("Camera feedback on", { timeout: 60_000 });
  // Wait until frames have really been analysed (a fixed wait was flaky on slow CI runners):
  // the live cues show a measured eye-contact percentage once MediaPipe has read some frames.
  await page.getByRole("button", { name: "Questions, notes and options" }).click();
  await page.getByLabel("Show live cues (pace, eye contact)").check();
  await expect(page.getByLabel("Live cues", { exact: true })).toContainText(/Eye contact \d+%/, { timeout: 60_000 });
  await page.getByRole("button", { name: "Questions, notes and options" }).click();
  // Panel round: the HR manager opens with a behavioural question.
  await expect(page.getByTestId("speaker")).toContainText("Arjun");
  const speakers = new Set<string>();
  const onReport = () => /\/sessions\/[^/]+\/report$/.test(new URL(page.url()).pathname);
  for (let i = 0; i < 8 && !onReport(); i++) {
    const question = page.getByTestId("question");
    const turnId = await question.getAttribute("data-turn");
    speakers.add((await page.getByTestId("speaker").textContent()) ?? "");
    await page.getByTestId("type-toggle").click();          // the typing sheet opens above the bar
    await page.getByPlaceholder("Type your answer…").fill(ANSWER);
    await page.getByRole("button", { name: "Send answer" }).click();
    // Next question (a new turn id) or, after the last answer, the report.
    await expect.poll(async () => onReport() || (await question.getAttribute("data-turn", { timeout: 1000 }).catch(() => turnId)) !== turnId,
                      { timeout: 30_000 }).toBe(true);
  }
  await expect(page).toHaveURL(/\/sessions\/[^/]+\/report$/);
  expect([...speakers].some((s) => s.includes("Priya"))).toBe(true);   // the technical lead asks too

  // ── report: polls while answers are scored ────────────────────────────────
  await expect(page.getByRole("heading", { name: "Interview report" })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByTestId("overall-score")).toHaveText("75");   // fake judge: every criterion 4/5
  await expect(page.getByRole("heading", { name: "Practise next" })).toBeVisible();
  // The same report as a PDF, made on the server.
  const pdf = page.waitForEvent("download");
  await page.getByTestId("download-pdf").click();
  const file = await pdf;
  expect(file.suggestedFilename()).toMatch(/^interview-report-\d{4}-\d{2}-\d{2}\.pdf$/);
  const bytes = await readFile((await file.path())!);
  expect(bytes.subarray(0, 5).toString()).toBe("%PDF-");
  // Questions are written for this resume and JD; the report shows what each was based on.
  await expect(page.getByTestId("grounding").first()).toHaveText(/^Based on (your resume|the job description): “.+”$/);
  await expect(page.getByTestId("asked-by").first()).toContainText("Arjun");
  // Camera feedback: the fake camera shows no face, so eye contact is a measured 0% (not "—"),
  // and posture has no shoulders to score.
  await expect(page.getByTestId("eye-contact")).toContainText(/Eye contact\s*\d+%/);
  await expect(page.getByTestId("posture")).toContainText("Posture");
  // Tracing: tokens, cost (local models are free) and reply latency for the session.
  await expect(page.getByTestId("usage")).toContainText(/Model usage: [\d,]+ tokens in \d+ calls · cost ₹0 \(\$0\): local models · reply time median \d+\.\d s/);

  // ── progress page lists the interview ─────────────────────────────────────
  await page.getByRole("navigation").getByRole("link", { name: "Progress" }).click();
  await expect(page.getByRole("heading", { name: "Your progress" })).toBeVisible();
  // Practice plan: the fake judge scores every answer 4/5, so no skill is weak yet.
  await expect(page.getByTestId("practice-plan")).toContainText("Practice plan");
  await expect(page.getByTestId("practice-plan")).toContainText("short reviews after 1, 3, 7, 14 days");
  const row = page.getByRole("row", { name: /Backend Engineer/ });
  await expect(row).toBeVisible();
  await expect(row.getByRole("link", { name: "Report" })).toBeVisible();

  // ── settings: delete the account ──────────────────────────────────────────
  await page.getByRole("navigation").getByRole("link", { name: "Settings" }).click();
  await expect(page.getByTestId("usage-total")).toContainText(/Total so far: ₹0 \(\$0\): local models for [\d,]+ tokens in \d+ model calls across 1 interview\./);
  await page.getByRole("button", { name: "Delete account and data" }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole("heading", { name: /Practise a job interview/ })).toBeVisible();
  await expect(page.getByRole("link", { name: "Create an account" })).toBeVisible();   // signed out
});
