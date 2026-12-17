# Story 8.4 — End-to-end tests for the key journeys — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Playwright browser tests for UJ-1, UJ-2 and UJ-3 run against the real Docker stack (FakeAI) on every PR, on Chromium, WebKit and Firefox, at 360 px and desktop width. A failed journey blocks the merge and uploads a trace.

**Architecture:** FakeAI learns ONE fixed command (`fake-book: …`) that makes it call the `save_booking_details` tool. This is the only way a FakeAI chat can reach a Booking Request (user chose option A, 2026-12-17). The tests live in `frontend/e2e/` and run with `@playwright/test` against `https://localhost` (Caddy with a local certificate, from an E2E compose override). Each test makes its own fresh Business through the API (fast, no shared state), then drives the browser for the journey itself. A new CI job `e2e` starts the stack, runs the tests, and uploads the HTML report with traces.

**Tech Stack:** FastAPI (pytest in WSL), `@playwright/test`, Docker Compose, Caddy `tls internal`, GitHub Actions.

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 8.4: End-to-end tests for the key journeys". Issue #43. NFR-6, NFR-10, AR-16, AR-23, UX-DR35.

## Global Constraints

- FakeAI change: `fake.py` only, ONE new rule. Real adapters do not change. The echo stays exactly as it is.
- Command prefix: `fake-book:` (lower case, at the start of the newest Customer Message, after `strip()`). Fields: `key=value` pairs split by `;`. Keys: `name`, `phone`, `address`, `problem`, `service` (a Service NAME, matched case-insensitively, spaces collapsed, against the `- {service_id}: {name}` lines of the system prompt, `flow.py:149`). Only the five tool keys go out (`name, phone, address, problem, service_id`): `BookingDetailsIn` has `extra="forbid"` (`inbox/schemas.py:378`). Unknown keys are dropped. No Service match → no `service_id` key.
- E2E runs only with `AI_PROVIDER=fake`, `AI_MODEL=fake`, `AGENT_MONTHLY_BUDGET_USD=1000` (a local Valkey may hold real-AI spend for this month; `cap.py:96-99` refuses even a zero-cost model over budget).
- HTTPS: both cookies use the `__Host-` prefix, which needs `Secure`. WebKit stores Secure cookies only over HTTPS, even on localhost (WebKit bug 281149). So the E2E stack serves `https://localhost` with Caddy `tls internal`. Playwright uses `ignoreHTTPSErrors: true`.
- Browsers: Chromium, WebKit, Firefox. Widths: 360×740 (`phone`) and 1280×800 (`desktop`). Six projects: `{chromium,webkit,firefox}-{phone,desktop}`. Viewport only (no `isMobile`: Firefox does not support it).
- Test files end in `.e2e.ts` (Vitest's default pattern does NOT match them; no Vitest config change).
- API writes from tests send `Origin: https://localhost` (`origin_guard.py:20-26`).
- Selectors: roles and labels only, `exact: true` on short button names (`Confirm`, `Book`). No new `data-testid`. No app code change for the tests.
- Timeouts (config): `timeout: 90_000`, `expect: { timeout: 15_000 }` (the Chat Page polls every 5 s). The one exception: "Confirmed" uses `6_000` (5 s poll + 1 s), with the clock started after the confirm POST answers.
- No `waitForTimeout` anywhere.
- CI: `retries: 2`, `workers: 2` (the Docker stack and the browsers share the runner's 4 vCPUs), `trace: "retain-on-failure"`, report artifact `playwright-report` on failure.
- Job order: `test` → (`eval` ∥ `e2e`) → `build` (`needs: [eval, e2e]`) → `deploy`. Side by side is faster; deploy is still gated by both.
- Required checks on main: add `e2e` — only after the user says yes (outward-facing GitHub setting).

## Review Focus

1. A FakeAI chat that never sends `fake-book:`, or a `script` test → behaviour byte-for-byte unchanged (all integration tests stay green). (Task 1)
2. `fake-book:` with a Service name in other case or extra spaces → still finds the id. A name that is not a Service, or an unknown key → no crash, only known keys sent. (Task 1)
3. `fake-book:` when `save_booking_details` is not offered (not at `collect`, or `may_call_tools=False`), or after the tool already ran this turn → no tool call, the normal echo. (Task 1)
4. The real clipboard differs per browser → UJ-3 stubs `navigator.clipboard.writeText` and reads what the page tried to copy; the "Could not copy" fallback stays covered by its unit test. (Task 4)
5. Cold Next.js on the first CI request → CI waits until `https://localhost/` answers before tests start; tests wait on visible elements only. (Task 6)

## Known limits (accepted)

- UJ-1 shows the "Confirmed:" system message, not a badge: the Chat Page has no badge (Story 6.8 design).
- UJ-2 "Customer asks for a person" is played by the other-language handoff (FR-19: a Tamil message hands off at once). FakeAI cannot call `hand_off` on English text. That handoff already pauses the Agent, so it IS the take-over: the view shows "Give back to Agent", never "Take over".
- The E2E job builds both images from scratch each run (a few minutes). Cache reuse is a later speed-up.
- Rate limits cannot be switched off, but every limiter key includes the Business id (`inbox/router.py:127`, `poll.py:165`, `inbox/service.py:403`). A fresh Business per test means no shared limit.
- `otel-collector` is not started in E2E, so `compose.log` shows export errors. Not fatal.

## Learning tags

| File | Tag |
|---|---|
| `backend/app/modules/agent/adapters/fake.py`, `backend/tests/unit/test_agent_ai.py` | CORE (the AI port: a deterministic fake that obeys the same tool contract) |
| `frontend/e2e/journeys/*.e2e.ts` | CORE (what a journey test proves, and how it waits) |
| `frontend/e2e/support/api.ts` | STANDARD (test data set up through the API) |
| `frontend/playwright.config.ts`, `infra/compose/docker-compose.e2e.yml`, `Caddyfile.e2e`, `.github/workflows/ci.yml` | STANDARD |
| `package.json`, `package-lock.json`, `.gitignore`, `.dockerignore`, README lines | BOILERPLATE |

Checkpoints for the user: after Task 1 and after Task 3 (the CORE tasks).

---

### Task 0: Start

- [ ] Set `8-4-end-to-end-tests-for-the-key-journeys: in-progress` in `_bmad-output/implementation-artifacts/sprint-status.yaml`. Commit with this plan: `docs: Story 8.4 plan; in progress (#43)`.

---

### Task 1 (CORE): FakeAI understands `fake-book:`

**Files:**
- Modify: `backend/app/modules/agent/adapters/fake.py`
- Test: `backend/tests/unit/test_agent_ai.py` (exists)

**Interfaces:**
- Produces: `BOOKING_PREFIX = "fake-book:"` (module constant). `FakeAI.reply(...)` signature unchanged.
- Consumes: `ToolCall(call_id, name, arguments)`, `ToolSpec.name`, `Turn.role/text` (`app/modules/agent/ai.py`).

New rule, inserted AFTER the existing `script` check and BEFORE the echo: if `may_call_tools`, `not steps`, a tool named `save_booking_details` is in `tools`, and the newest turn is a Customer turn whose stripped text starts with `fake-book:` → return `AIReply("", input_words, 0, tool_call=ToolCall(call_id="fake-book", name="save_booking_details", arguments=…))`. Everything else falls through to the echo. (The speak-call echo of the `fake-book:` line passes `check_reply`: digits become `#`, the Service name is allowed, no money/time/date words. Chip taps reach the AI as `"(tapped the Accept button)"` / `"(tapped a time button)"`, `context.py:61-75`, which also pass.)

- [ ] **Step 1: Write the failing tests** (say each one's behaviour in one line first):
  - `test_fake_book_asks_for_save_tool` — system has `- 11111111-1111-1111-1111-111111111111: AC service`; turns `[customer "fake-book: name=Asha; phone=9876543210; address=12 MG Road; problem=AC not cooling; service=AC service"]`; tools include `save_booking_details` → `tool_call.name == "save_booking_details"`, `arguments == {"name": "Asha", "phone": "9876543210", "address": "12 MG Road", "problem": "AC not cooling", "service_id": "11111111-1111-1111-1111-111111111111"}`.
  - `test_fake_book_matches_service_name_ignoring_case_and_spaces` — `service=  ac   SERVICE ` → same `service_id`.
  - `test_fake_book_drops_unknown_service_and_keys` — `service=Plumbing; colour=red` → arguments have no `service_id` and no `colour`.
  - `test_fake_book_after_tool_step_echoes` — same input with one `ToolStep` in `steps` → `tool_call is None`, text starts with `"Fake reply: fake-book:"`.
  - `test_fake_book_without_save_tool_offered_echoes` — tools only `hand_off`; and separately `may_call_tools=False` → no tool call.
  - `test_fake_book_in_an_older_turn_does_nothing` — newest Customer turn is `"(tapped the Accept button)"` → echo, no tool call.
- [ ] **Step 2: Run, expect FAIL** — `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest tests/unit/test_agent_ai.py -q` → new tests fail.
- [ ] **Step 3: Implement** a private `_booking_arguments(text: str, system: str) -> dict[str, str]` (split after the prefix on `;`, then on the first `=`, strip; keep only the four text keys; map `service` → `service_id` via `re.compile(r"^- ([0-9a-f-]{36}): (.+)$", re.MULTILINE)` over `system`, compared after `" ".join(s.split()).casefold()`), and the rule in `reply()`. Comment: what the command is for (E2E reaches a Booking Request, Story 8.4) and that production never builds FakeAI with a paid provider.
- [ ] **Step 4: Run, expect PASS** — the unit file, then ALL integration tests: `wsl … uv run pytest tests/integration -q` → green (Review Focus 1).
- [ ] **Step 5:** `wsl … uv run ruff check . && uv run ruff format --check .` → clean.
- [ ] **Step 6: Commit** — `feat(agent): FakeAI fake-book command reaches a Booking Request (#43)`.

**CHECKPOINT** for the user.

---

### Task 2 (STANDARD): HTTPS E2E stack, Playwright set up, API helper

**Files:**
- Create: `infra/compose/docker-compose.e2e.yml`, `infra/compose/Caddyfile.e2e`, `frontend/playwright.config.ts`, `frontend/e2e/support/api.ts`, `frontend/e2e/smoke.e2e.ts`
- Modify: `frontend/package.json` (devDependency `@playwright/test`, exact; script `"e2e": "playwright test"`), `frontend/package-lock.json`, `frontend/.gitignore` and `frontend/.dockerignore` (`/playwright-report`, `/test-results`, `/blob-report`; `.dockerignore` also `/e2e`)

`docker-compose.e2e.yml` (override): `caddy` mounts `./Caddyfile.e2e` at `/etc/caddy/Caddyfile` and publishes `443:443`; `worker` env `AI_PROVIDER: fake`, `AI_MODEL: fake`, `AGENT_MONTHLY_BUDGET_USD: "1000"` (hard-coded, so a local `.env` cannot turn on a paid AI). `Caddyfile.e2e`: site `localhost { tls internal; … }` with the same `handle` blocks as `Caddyfile`. Comment why (WebKit + `__Host-` cookies).

Start command (WSL, from `infra/compose`): `docker compose -f docker-compose.yml -f docker-compose.e2e.yml up -d --build --wait caddy worker`.

**Interfaces (produced, used by Tasks 3–5):**
```ts
// frontend/e2e/support/api.ts
export const BASE_URL = "https://localhost";
export type Owner = { email: string; password: string; businessName: string };
export function newOwner(): Owner;   // email `e2e-${Date.now()}-${random}@example.com`, 16-char password
export async function signUp(request: APIRequestContext, owner: Owner): Promise<void>;   // POST /api/v1/signup {business_name,email,password} → 201
export async function addService(request: APIRequestContext, name: string, minutes: number, pricePaise: number): Promise<void>; // POST /api/v1/services {name,duration_minutes,price_paise,is_active:true} → 201
export async function openEveryDay(request: APIRequestContext): Promise<void>;  // PUT /api/v1/working-hours, monday…sunday {start_time:"06:00",end_time:"22:00"}
export async function chatSlug(request: APIRequestContext): Promise<string>;    // GET /api/v1/setup → chat_slug
export async function inviteStaff(request: APIRequestContext, email: string): Promise<string>; // POST /api/v1/team/invites {email,roles:["staff"]} → 201 {token}
export async function acceptInvite(request: APIRequestContext, token: string, password: string): Promise<void>; // POST /api/v1/invites/accept {token,password} → 200
export async function readyBusiness(page: Page): Promise<{ owner: Owner; slug: string }>; // signUp + addService("AC service", 60, 49900) + openEveryDay + chatSlug via page.request (the page's context is then logged in as the Owner)
```
Writes send `headers: { Origin: BASE_URL }`. Any unexpected status throws with the status and body. Check exact success codes against `frontend/openapi.json` while writing.

`playwright.config.ts`: `testDir: "./e2e"`, `testMatch: "**/*.e2e.ts"`, `timeout: 90_000`, `expect: { timeout: 15_000 }`, `use: { baseURL: BASE_URL, ignoreHTTPSErrors: true, trace: "retain-on-failure" }`, `retries: process.env.CI ? 2 : 0`, `workers: process.env.CI ? 2 : undefined`, `reporter: process.env.CI ? [["html", { open: "never" }], ["github"]] : "list"`, the six projects. No `webServer`. A comment: extra contexts from `browser.newContext()` take these `use` options too (baseURL, viewport, ignoreHTTPSErrors).

- [ ] **Step 1:** `npm i -D -E @playwright/test` in `frontend` (PowerShell); `npx playwright install chromium webkit firefox`.
- [ ] **Step 2: Failing smoke test** — `test("a fresh Business is ready to chat")`: `readyBusiness(page)`, `goto("/c/" + slug)`, `getByLabel("Message")` visible.
- [ ] **Step 3: Run, expect FAIL** — start the stack (command above), then `npx playwright test --project=chromium-desktop` → fails (`api.ts` missing).
- [ ] **Step 4: Implement** the override, Caddyfile, `api.ts`, config.
- [ ] **Step 5: Run, expect PASS on all six** — `npx playwright test e2e/smoke.e2e.ts` → 6 passed. **Go/no-go:** `webkit-phone` must pass (proves the HTTPS cookie fix). If it fails, stop and tell the user.
- [ ] **Step 6:** `npm run lint`, `npm run typecheck`, `npm test` → clean (Vitest skips `.e2e.ts`).
- [ ] **Step 7: Commit** — `test(e2e): HTTPS E2E stack, Playwright set up, smoke test (#43)`.

---

### Task 3 (CORE): UJ-1 — Customer books, Owner confirms, Chat Page shows "Confirmed"

**Files:** Create `frontend/e2e/journeys/uj1-book-and-confirm.e2e.ts`. Delete `frontend/e2e/smoke.e2e.ts`.

Two contexts: `owner` (the test's `page`, after `readyBusiness`) and `customer` (`browser.newContext()`).

- [ ] **Step 1: Write the test** ("a chat-made request, once confirmed, shows Confirmed to the Customer within 5 s"):
  1. Customer: `goto("/c/" + slug)`; fill `Message` with `fake-book: name=Asha; phone=9876543210; address=12 MG Road, Kochi; problem=AC not cooling; service=AC service`; click `Send`.
  2. Customer: in `getByRole("group", { name: "Quick replies" })` click button `/^Accept ₹/`.
  3. Customer: in that group click the first button matching `/^(Today|Tomorrow|Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b/`.
  4. Customer: `getByRole("status", { name: "Booking request" })` contains `Request sent`.
  5. Owner: `goto("/app/inbox")`; click `getByRole("link", { name: /New visitor/ }).first()` (fresh Business: one chat).
  6. Owner: `await Promise.all([page.waitForResponse(r => r.url().includes("/confirm") && r.request().method() === "POST" && r.ok()), page.getByRole("button", { name: "Confirm", exact: true }).click()])`.
  7. Customer: `expect(customer.getByRole("log").getByText(/^Confirmed:/)).toBeVisible({ timeout: 6_000 })` — comment: 5 s poll + 1 s, clock starts after the confirm answered.
- [ ] **Step 2: Run** `npx playwright test e2e/journeys/uj1* --project=chromium-desktop` → pass. If a selector misses, fix it from the component source; never add a sleep.
- [ ] **Step 3:** All six projects with `--repeat-each=2` → 12 passed.
- [ ] **Step 4: Commit** — `test(e2e): UJ-1 customer books, owner confirms (#43)`.

**CHECKPOINT** for the user.

---

### Task 4 (STANDARD): UJ-3 — Owner signs up, adds Services and Working Hours, copies the chat link

**Files:** Create `frontend/e2e/journeys/uj3-owner-setup.e2e.ts`. UI only (this journey IS the setup); only `newOwner()` from the helper.

- [ ] **Step 1: Write the test:**
  1. `page.addInitScript(() => { navigator.clipboard.writeText = async (text) => { (window as unknown as { copied: string }).copied = text; }; })` — comment: real clipboards differ per browser; we check what the page tried to copy.
  2. `goto("/signup")`; fill `Business name`, `Email`, `Password`; click `Create my Business`; `toHaveURL(/\/app$/)`.
  3. Click link `Add Services`; in `getByRole("form", { name: "Add a Service" })` fill `Name` `AC service`, `Duration (minutes)` `60`, `Price (₹)` `499`; click `Add Service`; expect button `Edit AC service` visible.
  4. `goto("/app/settings/hours")`; in `getByRole("group", { name: "Monday" })` check `Open`, fill `Start` `09:00`, `End` `18:00`; click `Save hours`; expect `Saved.`.
  5. `goto("/app")`; expect links `Add Services, done` and `Set Working Hours, done`; click button `Copy chat link`; expect `Copied`.
  6. `const link = await page.evaluate(() => (window as unknown as { copied: string }).copied)`; expect it to match `/^https:\/\/localhost\/c\/[a-z0-9-]+$/`; `goto(link)`; `Message` visible.
- [ ] **Step 2: Run** all six → 6 passed.
- [ ] **Step 3: Commit** — `test(e2e): UJ-3 owner signs up and shares the chat link (#43)`.

---

### Task 5 (STANDARD): UJ-2 — Customer asks for a person, Staff take over, book by hand, give back

**Files:** Create `frontend/e2e/journeys/uj2-staff-takeover.e2e.ts`.

Three contexts: owner (`page` + `readyBusiness`), staff (`browser.newContext()`; token from `inviteStaff(page.request, …)`, then `acceptInvite(staff.request, token, password)` logs the staff context in), customer (`browser.newContext()`).

- [ ] **Step 1: Write the test:**
  1. Customer: `goto("/c/" + slug)`; send `வணக்கம்`; log shows `Connecting you to the team`.
  2. Staff: `goto("/app/inbox")`; click `getByRole("link", { name: /New visitor/ }).first()`; status `Who replies` has text `You are replying. The Agent is paused.`; button `Give back to Agent` visible. (Comment: the handoff is the take-over; see Known limits.)
  3. Staff: fill `Reply` with `Hello, I can help`; send; Customer log shows `Hello, I can help`.
  4. Staff: click `Book a job`; `const sheet = staff.getByRole("dialog")`; `sheet.getByLabel("Service").selectOption({ label: "AC service" })`; `sheet.getByLabel("Time").selectOption({ index: 1 })`; `sheet.getByRole("button", { name: "Book", exact: true }).click()`; `expect(sheet.getByRole("status")).toHaveText(/^Booked: AC service/)`; press `Escape`; `expect(sheet).toBeHidden()`.
  5. Staff: click `Give back to Agent`; status `Who replies` has text `Agent is replying`.
- [ ] **Step 2: Run** all six → 6 passed.
- [ ] **Step 3: Commit** — `test(e2e): UJ-2 staff take over, book by hand, give back (#43)`.

---

### Task 6 (STANDARD): CI job `e2e`, docs, required check

**Files:** Modify `.github/workflows/ci.yml`, `README.md` (an "E2E tests" section: start command, `npm run e2e`, how to open a trace with `npx playwright show-report`).

Job `e2e`: `needs: test`, `ubuntu-latest`, `timeout-minutes: 30`. Steps: checkout; setup-node 24 with npm cache; `npm ci` in `frontend`; `npx playwright install --with-deps chromium webkit firefox`; the compose start command (Task 2); wait for the frontend: `curl -kfsS --retry 30 --retry-delay 2 --retry-all-errors https://localhost/ -o /dev/null`; `npm run e2e` with `CI: "true"`; `if: failure()`: `docker compose … logs --no-color > compose.log`, then `actions/upload-artifact` (same pin style as the file) of `frontend/playwright-report` and `infra/compose/compose.log`, `retention-days: 14`. `build` becomes `needs: [eval, e2e]`. Update the header comment (job order and why side by side).

- [ ] **Step 1:** Edit the workflow and README.
- [ ] **Step 2:** Push; open the PR as draft; `gh pr checks --watch` → `e2e` green.
- [ ] **Step 3: Prove the failure path** — one throwaway commit breaks one assert (`/^Confirmed:/` → `/^Confirmedx:/`); `e2e` fails, the artifact holds a trace; `git revert` it → green.
- [ ] **Step 4:** Ask the user, then add `e2e` to main's required checks (`gh api -X PATCH repos/nithinmanayilghub/sevadesk/branches/main/protection/required_status_checks` with contexts `lint, test, eval, build, e2e`).
- [ ] **Step 5: Commit** — `ci: E2E journeys on every PR, report on failure (#43)`.

---

### Task 7: Finish

- [ ] Opus whole-branch review; fix findings.
- [ ] mattpocock code-review before marking the PR ready.
- [ ] Sprint status `done` on the branch; then `docs/agents/after-story.md`.
