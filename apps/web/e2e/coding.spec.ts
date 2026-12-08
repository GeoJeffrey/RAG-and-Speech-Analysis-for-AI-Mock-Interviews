import { expect, test } from "@playwright/test";

/**
 * The coding round (CODING_ROUND=1 in the e2e API, local-process sandbox): start it from the
 * setup page without documents, run the starter code on the examples, edit it, submit, and read
 * the interviewer's feedback (the fake model's review) and the coding score.
 */
test("coding round: run, submit and feedback", async ({ page }) => {
  test.setTimeout(120_000);
  page.on("dialog", (d) => d.accept());
  await page.goto("/login?mode=register");
  await page.getByLabel("Name").fill("Coder");
  await page.getByLabel("Email").fill(`coder-${Date.now()}@example.com`);
  await page.getByLabel("Password").fill("password123");
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/sessions\/new$/);

  await page.getByRole("button", { name: /practise a coding problem/ }).click();
  await expect(page.getByRole("radio", { name: /Coding/ })).toBeChecked();
  await page.getByLabel("Difficulty").selectOption("easy");
  await page.getByRole("button", { name: "Start coding round" }).click();
  await expect(page).toHaveURL(/\/coding\/[0-9a-f-]+$/);

  await expect(page.getByRole("timer")).toBeVisible();
  await expect(page.getByTestId("code-editor").locator(".cm-content")).toContainText("def ");
  await expect(page.getByRole("note")).toContainText("not a security boundary");   // no Docker in e2e

  await page.getByRole("button", { name: "Run examples" }).click();
  await expect(page.getByRole("region", { name: "Run result" })).toContainText("0 of 2 tests passed");

  // Type into the editor: the starter returns None, so this still fails, but proves edits reach the run.
  await page.getByTestId("code-editor").locator(".cm-content").click();
  await page.keyboard.press("Control+End");
  await page.keyboard.type("\n# checked in the browser test\n");
  await page.getByRole("button", { name: "Submit" }).click();

  const result = page.getByRole("region", { name: "Result" });
  await expect(result).toContainText("tests passed");
  await expect(result).toContainText("Hidden test");
  await expect(result.getByText("How would you handle")).toBeVisible({ timeout: 30_000 });
  await expect(result).toContainText("Coding score");
  // After submitting, the editor is replaced by the submitted code, read-only.
  await expect(page.getByRole("region", { name: "Your solution" }).locator("pre.code-final")).toContainText("checked in the browser test");
});
