// UJ-3 (Story 8.4, NFR-10): a new Owner signs up, adds a Service and Working Hours, and copies the
// chat link. All through the screens: here the setup IS the journey.
import { expect, test } from "@playwright/test";
import { BASE_URL, newOwner } from "../support/api";

test("owner signs up, sets up, and copies the chat link", async ({ page }) => {
  // Real clipboards differ per browser (permissions, headless rules). We check what the page TRIED
  // to copy: this stub keeps the text in the page. The "Could not copy" path has its own unit test.
  await page.addInitScript(() => {
    navigator.clipboard.writeText = async (text: string) => {
      (window as unknown as { copied: string }).copied = text;
    };
  });
  const owner = newOwner();

  // 1. Sign up.
  // Wait until React has taken over the form (hydration). The form is in the server HTML, so a
  // person can type before that, and React does not see that text: the next field's change
  // draws "Business name" again from React's empty value (seen on WebKit phone). React marks
  // each element it has taken over with a "__reactFiber$…" property; we wait for that mark.
  // ("networkidle" was not enough: a slow phone can still be hydrating then.)
  await page.goto("/signup");
  await page.waitForFunction(() => {
    const input = document.getElementById("business_name");
    return input !== null && Object.keys(input).some((key) => key.startsWith("__reactFiber$"));
  });
  await page.getByLabel("Business name").fill(owner.businessName);
  await page.getByLabel("Email").fill(owner.email);
  await page.getByLabel("Password").fill(owner.password);
  await page.getByRole("button", { name: "Create my Business" }).click();
  await expect(page).toHaveURL(/\/app$/);

  // 2. Add a Service (from the setup checklist).
  await page.getByRole("link", { name: "Add Services" }).click();
  const form = page.getByRole("form", { name: "Add a Service" });
  await form.getByLabel("Name").fill("AC service");
  await form.getByLabel("Duration (minutes)").fill("60");
  await form.getByLabel("Price (₹)").fill("499");
  await form.getByRole("button", { name: "Add Service" }).click();
  await expect(page.getByRole("button", { name: "Edit AC service" })).toBeVisible();

  // 3. Open on Monday, 09:00–18:00.
  await page.goto("/app/settings/hours");
  const monday = page.getByRole("group", { name: "Monday" });
  await monday.getByLabel("Open").check();
  await monday.getByLabel("Start").fill("09:00");
  await monday.getByLabel("End").fill("18:00");
  await page.getByRole("button", { name: "Save hours" }).click();
  await expect(page.getByText("Saved.")).toBeVisible();

  // 4. Both steps done: the checklist offers the Copy button.
  await page.goto("/app");
  await expect(page.getByRole("link", { name: "Add Services, done" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Set Working Hours, done" })).toBeVisible();
  await page.getByRole("button", { name: "Copy chat link" }).click();
  // The button, not the screen-reader note "Link copied".
  await expect(page.getByRole("button", { name: "Copied" })).toBeVisible();

  // 5. The copied link opens this Business's Chat Page.
  const link = await page.evaluate(() => (window as unknown as { copied: string }).copied);
  // On this site (local or AWS, see BASE_URL), then "/c/<slug>".
  expect(link.startsWith(`${BASE_URL}/c/`)).toBe(true);
  expect(link).toMatch(/\/c\/[a-z0-9-]+$/);
  await page.goto(link);
  await expect(page.getByLabel("Message")).toBeVisible();
});
