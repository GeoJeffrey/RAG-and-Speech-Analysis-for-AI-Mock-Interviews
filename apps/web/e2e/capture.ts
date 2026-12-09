import { expect, Page } from "@playwright/test";

/**
 * Helpers for the screenshot and README-GIF specs (npm run screenshots, npm run media). They talk to the
 * fake model server in demo mode (tests/fake_demo.py): it knows the demo interview, so it can say which
 * answer to type for the question on screen, and what the camera would have measured for it.
 */
const LLM = `http://127.0.0.1:${process.env.FAKE_LLM_PORT ?? 11999}`;

export async function demoDocuments(): Promise<{ resume: string; jd: string }> {
  return (await fetch(`${LLM}/demo/documents`)).json();
}

type Camera = { eye_contact_pct?: number; posture_score?: number; fidget_index?: number };

/**
 * The browser measures eye contact and posture from the camera and sends the numbers with each answer.
 * The capture camera is a silhouette with no face to measure, so this adds the numbers for the answer
 * about to be sent to the message on the live socket. Nothing in the app changes.
 */
export async function watchCamera(page: Page) {
  const next: { values: Camera } = { values: {} };
  await page.routeWebSocket(/\/live$/, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((message) => {
      if (typeof message === "string") {
        try {
          const body = JSON.parse(message);
          if (body.type === "text_answer") message = JSON.stringify({ ...body, ...next.values });
        } catch { /* not JSON: pass it on */ }
      }
      server.send(message);
    });
  });
  return next;
}

/** The answer to type for the question on screen; sets the camera numbers that go with it. */
export async function currentAnswer(page: Page, camera: { values: Camera }): Promise<string> {
  const shown = await page.getByTestId("question").innerText();
  const found: { answer: string; signals: Camera } = await (await fetch(`${LLM}/demo/answer?q=${encodeURIComponent(shown)}`)).json();
  camera.values = found.signals;
  return found.answer;
}

// A correct answer for each easy problem, so the coding clip ends on passing tests.
const SOLUTIONS: Record<string, string> = {
  "Two Sum": "def two_sum(nums, target):\n    seen = {}\n    for i, n in enumerate(nums):\n        if target - n in seen:\n            return [seen[target - n], i]\n        seen[n] = i",
  "Binary Search": "def search(nums, target):\n    lo, hi = 0, len(nums) - 1\n    while lo <= hi:\n        mid = (lo + hi) // 2\n        if nums[mid] == target:\n            return mid\n        if nums[mid] < target:\n            lo = mid + 1\n        else:\n            hi = mid - 1\n    return -1",
  "Best Day to Sell": "def max_profit(prices):\n    best, low = 0, float(\"inf\")\n    for p in prices:\n        low = min(low, p)\n        best = max(best, p - low)\n    return best",
  "Reverse Words": "def reverse_words(s):\n    return \" \".join(reversed(s.split()))",
  "Valid Brackets": "def is_valid(s):\n    pairs = {\")\": \"(\", \"]\": \"[\", \"}\": \"{\"}\n    stack = []\n    for c in s:\n        if c in pairs:\n            if not stack or stack.pop() != pairs[c]:\n                return False\n        else:\n            stack.append(c)\n    return not stack",
};

/**
 * Types a correct solution into the coding round's editor, a line at a time (so the editor's auto-indent
 * and auto-close do not get in the way), for whichever easy problem was picked.
 */
export async function writeSolution(page: Page, pauseMs = 0) {
  const title = (await page.getByRole("heading", { level: 1 }).innerText()).trim();
  const solution = SOLUTIONS[title];
  expect(solution, `no solution for "${title}"`).toBeTruthy();
  await page.getByTestId("code-editor").locator(".cm-content").click();
  await page.keyboard.press("Control+A");
  await page.keyboard.press("Delete");
  for (const line of solution.split("\n")) {
    await page.keyboard.insertText(line + "\n");
    if (pauseMs) await page.waitForTimeout(pauseMs);
  }
}
