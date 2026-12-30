// UJ-1 (Story 8.4, NFR-10): the Customer books in the chat, the Owner confirms, and the Chat Page
// shows "Confirmed" within 5 s. Then the job is on the Jobs page (Story 9.1), and the Customer sees
// each job step in the chat (Story 9.3). Two browser contexts = two people on two devices.
import { expect, test, type Locator } from "@playwright/test";
import { readyBusiness, SERVICE_NAME } from "../support/api";
import { customerSends, openFirstChat } from "../support/chat";

// FakeAI's one command (agent/adapters/fake.py): it saves these details, like a real AI would
// after a few messages. The rest of the journey is the real code: price, times, request.
const BOOK_LINE = `fake-book: name=Asha; phone=9876543210; address=12 MG Road, Kochi; problem=AC not cooling; service=${SERVICE_NAME}`;

test("customer books, owner confirms, chat shows Confirmed", async ({ page: owner, browser }) => {
  const { slug } = await readyBusiness(owner);
  // A second context: its own cookies, so this is a stranger, not the Owner.
  const customer = await (await browser.newContext()).newPage();

  // 1. The Customer gives the details.
  await customer.goto(`/c/${slug}`);
  await customerSends(customer, BOOK_LINE);

  // 2. Accept the Price, then 3. pick the first free time. The chips come with the Agent's reply.
  const chips = customer.getByRole("group", { name: "Quick replies" });
  await chips.getByRole("button", { name: /^Accept ₹/ }).click();
  // Time labels: "Today 4:30 pm", "Tomorrow 10:00 am", "Thu 10 Dec, 12:00 pm" (never "Other times").
  const firstTime = chips.getByRole("button", { name: /^(Today|Tomorrow|Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b/ }).first();
  const pickedTime = await firstTime.innerText();
  await firstTime.click();

  // 4. The request is sent.
  await expect(customer.getByRole("status", { name: "Booking request" })).toContainText("Request sent");

  // 5. The Owner opens the chat and confirms.
  await openFirstChat(owner);
  await Promise.all([
    owner.waitForResponse((r) => r.url().includes("/confirm") && r.request().method() === "POST" && r.ok()),
    owner.getByRole("button", { name: "Confirm", exact: true }).click(),
  ]);

  // 6. Within 5 s. The Chat Page polls every 5 s, so 6 s = one poll + 1 s for the request.
  //    The clock starts after the confirm answered, so its own time does not count.
  //    CI retries could let a slower poll pass by luck; the 5 s interval itself is pinned by the
  //    unit tests in src/lib/useLiveThread.test.ts.
  await expect(customer.getByRole("log").getByText(/^Confirmed:/)).toBeVisible({ timeout: 6_000 });

  // 7. Story 9.1: the Owner is the one Technician, so the job is on their Jobs page, with the
  //    address and the problem that the Customer gave in the chat.
  await owner.goto("/app/jobs");
  const job = owner.getByRole("article");
  await expect(job).toContainText("12 MG Road, Kochi");
  await expect(job).toContainText("AC not cooling");
  await expect(job.getByRole("link", { name: "Call Asha" })).toBeVisible();
  await expect(job.getByRole("link", { name: "Open map for Asha" })).toBeVisible();

  // 8. The five tabs fit (NFR-6): each one is inside the screen, and no label is wider than its
  //    tab. The phone projects are 360px wide.
  const tabs = owner.getByRole("link", { name: /^(Dashboard|Inbox|Jobs|Calendar|More)/ }).filter({ visible: true });
  await expect(tabs).toHaveCount(5);
  const screenWidth = owner.viewportSize()!.width;
  for (const tab of await tabs.all()) {
    const box = (await tab.boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(screenWidth);
    // + 1: browsers round part-pixel widths in different ways.
    expect(await tab.evaluate((link) => link.scrollWidth <= link.clientWidth + 1)).toBe(true);
  }
  expect(await owner.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(screenWidth);

  // 9. Story 9.3: each step of the job reaches the Customer's chat within one poll.
  //    A step works only from the job's day on. Late in the evening no 60-minute job fits today, so
  //    the first free time is tomorrow, and there is no step to tap.
  if (!pickedTime.startsWith("Today")) {
    test.info().annotations.push({ type: "job steps not tested", description: `The first free time was "${pickedTime}".` });
    return;
  }
  async function saveStep(tap: Locator, chatLine: RegExp) {
    // Listen before the tap: a fast answer must not come first.
    await Promise.all([
      owner.waitForResponse((r) => r.url().endsWith("/steps") && r.request().method() === "POST" && r.ok()),
      tap.click(),
    ]);
    await expect(customer.getByRole("log").getByText(chatLine)).toBeVisible({ timeout: 6_000 });
  }
  await saveStep(job.getByRole("button", { name: "On the way for Asha" }), /^On the way: AC service\.$/);
  await saveStep(job.getByRole("button", { name: "Started for Asha" }), /^Started: AC service\.$/);
  await job.getByRole("button", { name: "Done for Asha" }).click(); // asks first, so it saves nothing yet
  await saveStep(owner.getByRole("button", { name: "Yes", exact: true }), /^Done: AC service\.$/);
});
