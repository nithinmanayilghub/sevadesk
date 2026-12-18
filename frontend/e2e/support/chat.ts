// Steps that more than one journey clicks through (Story 8.4). api.ts makes the data; this file
// drives the pages, the way a person would.
import type { Page } from "@playwright/test";

/** The Customer types a Message on the Chat Page and sends it. */
export async function customerSends(customer: Page, text: string): Promise<void> {
  await customer.getByLabel("Message").fill(text);
  await customer.getByRole("button", { name: "Send" }).click();
}

/** A team member opens the Inbox and the first chat. A fresh Business has exactly one. */
export async function openFirstChat(member: Page): Promise<void> {
  await member.goto("/app/inbox");
  await member.getByRole("link", { name: /New visitor/ }).first().click();
}
