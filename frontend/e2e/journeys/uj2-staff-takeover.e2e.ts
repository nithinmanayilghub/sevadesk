// UJ-2 (Story 8.4, NFR-10): the Customer needs a person, Staff take the chat, book a job by hand,
// and give the chat back to the Agent. Three contexts = Owner, Staff and Customer.
import { expect, test } from "@playwright/test";
import { acceptInvite, inviteStaff, newOwner, readyBusiness } from "../support/api";

test("staff take over, book by hand, and give back", async ({ page: owner, browser }) => {
  const { slug } = await readyBusiness(owner);

  // The Owner invites a Staff member; joining logs the Staff context in.
  const staffLogin = newOwner(); // just a fresh email and password
  const token = await inviteStaff(owner.request, staffLogin.email);
  const staffContext = await browser.newContext();
  await acceptInvite(staffContext.request, token, staffLogin.password);
  const staff = await staffContext.newPage();
  const customer = await (await browser.newContext()).newPage();

  // 1. The Customer needs a person. FakeAI cannot ask for hand_off, so we use a real rule: a
  //    message in a script the Agent cannot read (Tamil: "Hello") goes to the team at once (FR-19).
  await customer.goto(`/c/${slug}`);
  await customer.getByLabel("Message").fill("வணக்கம்");
  await customer.getByRole("button", { name: "Send" }).click();
  await expect(customer.getByRole("log")).toContainText("Connecting you to the team");

  // 2. Staff open the chat. The handoff already paused the Agent: that IS the take-over.
  await staff.goto("/app/inbox");
  await staff.getByRole("link", { name: /New visitor/ }).first().click();
  const whoReplies = staff.getByRole("status", { name: "Who replies" });
  await expect(whoReplies).toHaveText("You are replying. The Agent is paused.");

  // 3. Staff reply; the Customer sees it.
  await staff.getByLabel("Reply").fill("Hello, I can help");
  await staff.getByRole("button", { name: "Send" }).click();
  await expect(customer.getByRole("log")).toContainText("Hello, I can help");

  // 4. Staff book the job by hand. The sheet stays open and says "Booked: …"; Escape closes it.
  await staff.getByRole("button", { name: "Book a job" }).click();
  const sheet = staff.getByRole("dialog");
  await sheet.getByLabel("Service").selectOption({ label: "AC service" });
  await sheet.getByLabel("Time").selectOption({ index: 1 }); // index 0 is "Pick a time"
  await sheet.getByRole("button", { name: "Book", exact: true }).click();
  await expect(sheet.getByRole("status")).toHaveText(/^Booked: AC service/);
  await staff.keyboard.press("Escape");
  await expect(sheet).toBeHidden();

  // 5. Give the chat back to the Agent.
  await staff.getByRole("button", { name: "Give back to Agent" }).click();
  await expect(whoReplies).toHaveText("Agent is replying");

  // 6. The Agent answers again. Then Staff take over by hand, with the button.
  await customer.getByLabel("Message").fill("Thank you");
  await customer.getByRole("button", { name: "Send" }).click();
  await expect(customer.getByRole("log")).toContainText("Fake reply: Thank you");
  await staff.getByRole("button", { name: "Take over" }).click();
  await expect(whoReplies).toHaveText("You are replying. The Agent is paused.");
});
