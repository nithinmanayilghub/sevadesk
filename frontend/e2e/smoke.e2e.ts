// Smoke test (Story 8.4, Task 2): the stack is up, the API helper works, and the cookie survives
// in every browser. UJ-1 replaces it later.
import { expect, test } from "@playwright/test";
import { readyBusiness } from "./support/api";

test("a fresh Business is ready to chat", async ({ page }) => {
  const { slug } = await readyBusiness(page);
  await page.goto(`/c/${slug}`);
  await expect(page.getByLabel("Message")).toBeVisible();
});
