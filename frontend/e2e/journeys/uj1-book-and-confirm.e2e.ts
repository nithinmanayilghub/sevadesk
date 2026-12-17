// UJ-1 (Story 8.4, NFR-10): the Customer books in the chat, the Owner confirms, and the Chat Page
// shows "Confirmed" within 5 s. Two browser contexts = two people on two devices.
import { expect, test } from "@playwright/test";
import { readyBusiness } from "../support/api";

// FakeAI's one command (agent/adapters/fake.py): it saves these details, like a real AI would
// after a few messages. The rest of the journey is the real code: price, times, request.
const BOOK_LINE =
  "fake-book: name=Asha; phone=9876543210; address=12 MG Road, Kochi; problem=AC not cooling; service=AC service";

test("customer books, owner confirms, chat shows Confirmed", async ({ page: owner, browser }) => {
  const { slug } = await readyBusiness(owner);
  // A second context: its own cookies, so this is a stranger, not the Owner.
  const customer = await (await browser.newContext()).newPage();

  // 1. The Customer gives the details.
  await customer.goto(`/c/${slug}`);
  await customer.getByLabel("Message").fill(BOOK_LINE);
  await customer.getByRole("button", { name: "Send" }).click();

  // 2. Accept the Price, then 3. pick the first free time. The chips come with the Agent's reply.
  const chips = customer.getByRole("group", { name: "Quick replies" });
  await chips.getByRole("button", { name: /^Accept ₹/ }).click();
  // Time labels: "Today 4:30 pm", "Tomorrow 10:00 am", "Thu 10 Dec, 12:00 pm" (never "Other times").
  await chips
    .getByRole("button", { name: /^(Today|Tomorrow|Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b/ })
    .first()
    .click();

  // 4. The request is sent.
  await expect(customer.getByRole("status", { name: "Booking request" })).toContainText("Request sent");

  // 5. The Owner opens the chat (a fresh Business has exactly one) and confirms.
  await owner.goto("/app/inbox");
  await owner.getByRole("link", { name: /New visitor/ }).first().click();
  await Promise.all([
    owner.waitForResponse((r) => r.url().includes("/confirm") && r.request().method() === "POST" && r.ok()),
    owner.getByRole("button", { name: "Confirm", exact: true }).click(),
  ]);

  // 6. Within 5 s. The Chat Page polls every 5 s, so 6 s = one poll + 1 s for the request.
  //    The clock starts after the confirm answered, so its own time does not count.
  //    CI retries could let a slower poll pass by luck; the 5 s interval itself is pinned by the
  //    unit tests in src/lib/useLiveThread.test.ts.
  await expect(customer.getByRole("log").getByText(/^Confirmedx:/)).toBeVisible({ timeout: 6_000 });
});
