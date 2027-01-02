// The Owner Assistant (Story 10.2, FR-35 to FR-37): the Owner asks a question, reloads the page, and
// opens the saved answer. The fresh Business has no jobs, so the answer has no number.
import { expect, test } from "@playwright/test";
import { readyBusiness } from "../support/api";

// FakeAI's command for the Ask page (agent/adapters/fake.py): it fills in this report request, like a
// real AI would for "How many jobs did we finish this month?". The rest is the real code.
const ASK_LINE = "fake-ask: topic=completed_jobs; period=this_month";

test("owner asks, reloads, and opens the saved answer", async ({ page }) => {
  await readyBusiness(page);

  // 1. Ask. The AI's words are on top, and the answer that code wrote is below them.
  await page.goto("/app/ask");
  await page.getByLabel("Your question").fill(ASK_LINE);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const answer = page.getByRole("region", { name: "Answer" });
  await expect(answer).toContainText("Fake reply:");
  await expect(answer).toContainText("Nothing found for this period.");

  // 2. After a reload the answer is in the list. 3. A tap opens it.
  await page.reload();
  const saved = page.getByRole("button", { name: /Finished jobs · This month/ });
  await expect(saved).toHaveCount(1);
  await expect(answer).toHaveCount(0);
  await saved.click();
  await expect(answer).toContainText("Asked ");
  await expect(answer).toContainText("Nothing found for this period.");

  // 4. Ask again: a second saved answer.
  await answer.getByRole("button", { name: "Ask again" }).click();
  await expect(saved).toHaveCount(2);

  // 5. Nothing is wider than the screen (NFR-6). The phone projects are 360px wide.
  const screenWidth = page.viewportSize()!.width;
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(screenWidth);
});
