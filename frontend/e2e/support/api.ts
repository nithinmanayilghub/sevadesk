// Test data through the API (Story 8.4). Each journey makes its OWN fresh Business, so tests never
// share state and can run side by side. The API is much faster than clicking through forms; only
// UJ-3 clicks through setup, because there the setup IS the journey.
import type { APIRequestContext, APIResponse, Page } from "@playwright/test";

// Default: the local E2E stack (infra/compose/docker-compose.e2e.yml). HTTPS: see Caddyfile.e2e for why.
// Story 8.5: E2E_BASE_URL points the same tests at AWS, e.g. https://<id>.cloudfront.net.
// A trailing "/" is cut off: the Origin header below must equal the site exactly, or writes get 403.
export const BASE_URL = (process.env.E2E_BASE_URL ?? "https://localhost").replace(/\/+$/, "");

// The backend refuses a write without an Origin that matches the site (core/origin_guard.py).
// A browser adds it by itself; an API call from a test must add it by hand.
const WRITE = { headers: { Origin: BASE_URL } };

export type Owner = { email: string; password: string; businessName: string };

/** A new Owner nobody has used: a unique email each call. */
export function newOwner(): Owner {
  const id = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  return { email: `e2e-${id}@example.com`, password: "e2e-password-16c", businessName: `E2E Cooling ${id}` };
}

/** Fail loudly, with what the server said, when a call does not answer the status we expect. */
async function expectStatus(response: APIResponse, status: number, what: string): Promise<void> {
  if (response.status() !== status) {
    throw new Error(`${what}: expected ${status}, got ${response.status()}: ${await response.text()}`);
  }
}

/** Sign up. The answer sets the session cookie, so this request context is then the Owner. */
export async function signUp(request: APIRequestContext, owner: Owner): Promise<void> {
  const response = await request.post("/api/v1/signup", {
    ...WRITE,
    data: { business_name: owner.businessName, email: owner.email, password: owner.password },
  });
  await expectStatus(response, 201, "sign up");
}

export async function addService(
  request: APIRequestContext,
  name: string,
  minutes: number,
  pricePaise: number,
): Promise<void> {
  const response = await request.post("/api/v1/services", {
    ...WRITE,
    data: { name, duration_minutes: minutes, price_paise: pricePaise, is_active: true },
  });
  await expectStatus(response, 201, "add service");
}

/** Open all day, every day: a job today is possible at almost any hour (UJ-1 taps its steps). */
export async function openEveryDay(request: APIRequestContext): Promise<void> {
  const day = { start_time: "00:00", end_time: "23:59" };
  const days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"];
  const response = await request.put("/api/v1/working-hours", {
    ...WRITE,
    data: Object.fromEntries(days.map((name) => [name, day])),
  });
  await expectStatus(response, 200, "set working hours");
}

/** The Business's public chat slug: the Chat Page is /c/{slug}. */
export async function chatSlug(request: APIRequestContext): Promise<string> {
  const response = await request.get("/api/v1/setup");
  await expectStatus(response, 200, "read setup");
  return (await response.json()).chat_slug;
}

/** The Owner invites a Staff member. Returns the invite token. */
export async function inviteStaff(request: APIRequestContext, email: string): Promise<string> {
  const response = await request.post("/api/v1/team/invites", { ...WRITE, data: { email, roles: ["staff"] } });
  await expectStatus(response, 201, "invite staff");
  return (await response.json()).token;
}

/** Join with the invite. The answer sets the session cookie: this context is then the Staff member. */
export async function acceptInvite(request: APIRequestContext, token: string, password: string): Promise<void> {
  const response = await request.post("/api/v1/invites/accept", { ...WRITE, data: { token, password } });
  await expectStatus(response, 200, "accept invite");
}

/** The one Service readyBusiness adds. Journeys book it by this name. */
export const SERVICE_NAME = "AC service";

/**
 * A Business ready to chat: signed up, one Service (SERVICE_NAME, 60 min, ₹499), open every day.
 * page.request shares the page's cookies, so the page is logged in as the Owner afterwards.
 */
export async function readyBusiness(page: Page): Promise<{ owner: Owner; slug: string }> {
  const owner = newOwner();
  await signUp(page.request, owner);
  await addService(page.request, SERVICE_NAME, 60, 49_900);
  await openEveryDay(page.request);
  return { owner, slug: await chatSlug(page.request) };
}
