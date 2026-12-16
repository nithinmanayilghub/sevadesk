# Story 8.1: Owner Dashboard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/app` shows Owner and Staff one live screen: today's confirmed jobs, waiting Booking Requests (the same card as the chat), Conversations in Handoff, and two "this week" counts.

**Architecture:** A new `dashboard` backend module owns no tables. Its one route `GET /api/v1/dashboard` asks the `inbox`, `bookings` and `business` front doors (`service.py`) and returns one snapshot. `inbox` adds the Customer facts (it owns Customers), exactly as it already does for the chat's card and the Calendar. The frontend loads the snapshot with `useLoad`, keeps it live with the shared `usePoll` (5 s), and reuses `BookingRequestCard`'s inner view and `BookingDetailSheet`.

**Tech Stack:** FastAPI + SQLAlchemy + Pydantic (backend), Next.js + React + vitest (frontend), import-linter.

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 8.1: Owner Dashboard shows today at a glance" (FR-28, FR-18a, UX-DR10, UX-DR23, UX-DR25, AR-1, AR-2). Mock: `_bmad-output/planning-artifacts/ux-designs/ux-seva-desk-2026-11-01/mockups/key-dashboard.html`. GitHub issue #40.

## Global Constraints

- `dashboard` owns no tables: no `models.py`, no `repository.py`. It imports other modules only through `service.py` / `schemas.py` / `dependencies.py` (AR-1, AR-2). import-linter enforces it.
- Role check first in every service function: `accounts_service.require_roles(actor, Permission.SEE_DASHBOARD)` (Owner, Staff). Technician-only → 403.
- "Today" and "this week" use the Business clock (`business_service.business_clock(session)`), never UTC. Week = Monday 00:00 local to next Monday 00:00 local (same as the Calendar week view).
- No revenue: no money total anywhere in the response or the screen (FR-28). The card's "Price shown" stays (it is one quote, not revenue).
- Poll: every 5 s while visible, through `usePoll` only (AR-3); "Reconnecting…" after 3 failures (UX-DR25). The route counts against `inbox_service.count_inbox_poll(actor)` (AD-7: poll routes are rate-limited).
- No name, phone or address in any log or trace (AD-13).
- Backend tests: `wsl --cd "C:\Books\DataSense Community\Seva Desk\backend" -e bash -lc "uv run pytest <path> -q"`. Frontend tests: PowerShell in `frontend/`: `npx vitest run <path>`.
- API types: `uv run python -m app.export_openapi ../frontend/openapi.json` (WSL, in backend), then PowerShell `cd frontend; npm run gen:api; npm run typecheck`.

## Decisions the spec leaves open (made here)

- **"Confirmed Bookings this week"** = Bookings in state `confirmed` or `completed` whose `starts_at` is in this week. A completed job was confirmed; a cancelled one was not.
- **"New Conversations this week"** = Conversations whose `created_at` is in this week.
- **"Today's confirmed Bookings"** = today's Calendar day view, kept to state `confirmed` (a `completed` job no longer needs the Owner).
- **Waiting requests** = every LIVE request (`requested` and `expires_at > now`) of the Business, soonest expiry first. Not only today's.
- **First-run checklist:** keep Story 3.3's behaviour. It turns emerald when setup is done and stays, because its "Copy chat link" button stays useful (UX-DR23). Staff (not Owner) see no checklist.
- **Who sees the screen:** the `/app` layout already shows `NoAccess` without `see_dashboard` (`layout.tsx` + `lib/pages.ts`). The Dashboard adds no permission branch of its own.
- **Handoff rows show no Customer name or phone:** `InboxRow` has none yet (the Inbox list shows "New visitor" too). Out of scope.
- **429 text:** the Dashboard shares the Inbox poll budget, so a 429 says "The inbox is busy." Accepted.
- **Detail screens:** a job → `BookingDetailSheet` (the Calendar's detail sheet) opens on the Dashboard; a waiting request and a Handoff chat → `/app/inbox/{conversation_id}`; "Chats this week" → `/app/inbox`; "Jobs today" and "Bookings this week" → `/app/calendar`.

## Review Focus

1. **Day edge on the Business clock:** at Mon 00:00 IST it is still Sunday in UTC. "Today" and "this week" must follow India. → Task 3 test `test_today_and_week_follow_business_clock`.
2. **Expired but not swept:** a row still `requested` with `expires_at` in the past is not waiting. → Task 1 test `test_waiting_requests_skip_expired_and_decided`.
3. **Two cards on one page:** the card has fixed ids (`booking-request-heading`, `confirm-technician`); two cards would share them. → Task 4 builds both from `useId`; Task 5 test `two waiting requests each get their own card`.
4. **Technician-only User calls the API:** 403. → Task 3 test `test_technician_only_is_forbidden` (the screen itself is guarded by the layout).
5. **A tap during a poll:** a poll that started before Confirm lands after it, or reorders the list. → Task 5: `key={card.booking_id}`, the poll drops an aborted answer, test `a confirmed request leaves after reload`.
6. **Another Business's data:** the snapshot holds only the caller's rows. → Task 3 adds `check_get_dashboard` to the isolation suite.

---

### Task 1: bookings front door — waiting requests and the week count (CORE)

**Files:**
- Modify: `backend/app/modules/bookings/schemas.py` (`BookingRequestOut`: add `conversation_id: uuid.UUID | None`)
- Modify: `backend/app/modules/bookings/repository.py` (two read methods)
- Modify: `backend/app/modules/bookings/service.py` (`open_request_for_chat` shares a builder; two new functions)
- Test: `backend/tests/integration/test_dashboard_bookings.py` (new; `pytestmark = pytest.mark.usefixtures("fixed_clock")`, helpers from `booking_helpers.py`)

**Interfaces:**
- Produces:
  - `bookings_service.waiting_requests(session: Session, actor: Actor) -> list[BookingRequestOut]` — Role check `SEE_DASHBOARD`; every live request, `expires_at` ascending. Service names and Technicians: ONE query each for the whole list.
  - `bookings_service.count_confirmed_starting_between(session: Session, actor: Actor, start: datetime, end: datetime) -> int` — Role check `SEE_DASHBOARD`; states `confirmed`, `completed`; `start <= starts_at < end`.
  - `BookingRequestOut.conversation_id: uuid.UUID | None` (filled by both `open_request_for_chat` and `waiting_requests`).
  - `BookingRepository.live_requests(now: datetime) -> list[Booking]` (uses existing `_open_request(now)`), `BookingRepository.count_starting_between(start, end, states: Collection[str]) -> int`.

- [ ] **Step 1: Write the failing tests** (before each, one line on the behaviour it checks)

```python
def test_waiting_requests_soonest_expiry_first(sign_up_owner): ...
    # two live requests, expires NOW+2h and NOW+1h -> [the 1h one, the 2h one]
    # each has service_name, price_paise=49900, timezone="Asia/Kolkata", actions include "confirm"

def test_waiting_requests_skip_expired_and_decided(sign_up_owner): ...
    # rows: requested+expires_at=NOW-1min, declined, confirmed, one live -> only the live one

def test_week_count_keeps_confirmed_and_completed(sign_up_owner): ...
    # in-window: confirmed, completed, cancelled, requested; out-of-window confirmed -> 2

def test_technician_only_cannot_read_waiting_requests(...): ...
    # Technician-only Actor -> pytest.raises(Forbidden)
```

- [ ] **Step 2: Run** `uv run pytest tests/integration/test_dashboard_bookings.py -q` → FAIL (`AttributeError: ... waiting_requests`).
- [ ] **Step 3: Implement.** Pull the body of `open_request_for_chat` after the row lookup into `_request_out_for_card(row, clock, permissions, service_names, technicians) -> BookingRequestOut`, so both callers build the same shape. `waiting_requests` fetches names/technicians once, then maps.
- [ ] **Step 4: Run** the new file plus `tests/integration/test_booking_requests.py` → PASS (the chat card is unchanged).
- [ ] **Step 5: Commit** `feat(bookings): waiting requests and week count for the Dashboard (#40)`.

**Checkpoint (CORE):** stop and explain the live-request filter and the one-query-per-list rule.

---

### Task 2: inbox front door — request cards, Handoff rows, new chats count (CORE)

**Files:**
- Modify: `backend/app/modules/inbox/repository.py` (`ConversationRepository.in_handoff()`, `count_created_between()`, `by_ids()`; `CustomerRepository.by_ids` already exists)
- Modify: `backend/app/modules/inbox/service.py`
- Test: `backend/tests/integration/test_dashboard_inbox.py` (new)

**Interfaces:**
- Consumes: Task 1 `waiting_requests`.
- Produces:
  - `inbox_service.waiting_request_cards(session, actor) -> list[BookingRequestCard]` — calls `bookings_service.waiting_requests` (its Role check runs first), then adds `customer_name`, `customer_phone`, `problem` with ONE query for the chats and ONE for the Customers. Same name rule as `booking_request_card`: `conversation.name or customer.name`. `booking_request_card` reuses the same helper `_card(request, conversation, customer) -> BookingRequestCard`.
  - `inbox_service.handoff_rows(session, actor) -> list[InboxRow]` — Role check `SEE_DASHBOARD`; state `handoff`, newest `last_message_at` first; `booking_badge` from `bookings_service.chat_request_badges` (one call).
  - `inbox_service.count_new_conversations(session, actor, start: datetime, end: datetime) -> int` — Role check `SEE_DASHBOARD`; `start <= created_at < end`.
  - `ConversationRepository.in_handoff() -> list[tuple[Conversation, Message]]` (same join shape as `inbox_page`), `ConversationRepository.count_created_between(start, end) -> int`, `ConversationRepository.by_ids(ids: set[uuid.UUID]) -> list[Conversation]` (like `CustomerRepository.by_ids`).
  - Update the comment above `INBOX_POLL_LIMIT`: the Dashboard is a 4th route on this budget (12 a minute; still room).

- [ ] **Step 1: Write the failing tests**

```python
def test_request_card_has_customer_facts(...): ...
    # chat name "Anil" saved on the Conversation, Customer phone "+919876543210"
    # -> card.customer_name == "Anil", customer_phone == "+919876543210", conversation_id == chat id

def test_request_card_without_name_or_phone(...): ...
    # chat-only Customer -> customer_name is None and customer_phone is None (UI shows "New visitor")

def test_handoff_rows_only_handoff_newest_first(...): ...
    # 3 chats: agent, handoff (older), handoff (newer) -> [newer, older]

def test_new_conversations_counted_in_window(...): ...
    # created_at inside and outside [start, end) -> counts only inside
```

Make the requests through the API (`/api/v1/c/{slug}/messages`) or `tests/integration/test_tenant_isolation.py::_b_request`'s pattern (quote → accept → `create_request`); set `created_at` / `state` with a direct `update()` where needed.

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** the three functions and two repository methods.
- [ ] **Step 4: Run** the new file plus `test_inbox_list.py` and `test_booking_requests.py` → PASS.
- [ ] **Step 5: Commit** `feat(inbox): Dashboard reads for request cards, Handoff chats and new chats (#40)`.

**Checkpoint (CORE):** stop and explain why Customer facts are added in `inbox`, not in `bookings` or `dashboard`.

---

### Task 3: the `dashboard` module and its route (CORE)

**Files:**
- Create: `backend/app/modules/dashboard/__init__.py`, `schemas.py`, `service.py`, `router.py`
- Modify: `backend/app/main.py` (include `dashboard_router.router`)
- Modify: `backend/pyproject.toml` (layers: replace `"app.modules.agent"` with the sibling layer `"app.modules.agent | app.modules.dashboard"` — neither may import the other; new forbidden contract "dashboard uses other modules only through their front doors": forbid `models`, `repository`, `router` of inbox, bookings, business, accounts, plus `inbox.poll`, `inbox.webchat`, `inbox.reply_dispatch`, `inbox.customer_chats`, `inbox.agent_chat`, `bookings.slots`, `business.chat_slug`)
- Modify: `backend/tests/integration/test_tenant_isolation.py` (`check_get_dashboard`, add to `ISOLATION_CHECKS`)
- Test: `backend/tests/integration/test_dashboard_api.py` (new; fixed clock)

**Interfaces:**
- Consumes: Tasks 1–2; `inbox_service.calendar(session, actor, "day", None) -> CalendarOut`; `business_service.business_clock(session)`; `inbox_service.count_inbox_poll(actor)`.
- Produces: `GET /api/v1/dashboard`, `operation_id="get_dashboard"`, responses 401/403/429/503 → `DashboardOut`:

```python
class DashboardOut(BaseModel):
    timezone: str                               # the Business timezone (UX-DR4)
    today: date                                 # the Business's date
    jobs_today: list[CalendarBooking]           # state "confirmed" only, by starts_at
    waiting_requests: list[BookingRequestCard]  # soonest expiry first
    handoffs: list[InboxRow]                    # newest first
    new_chats_this_week: int
    confirmed_bookings_this_week: int
```

`dashboard_service.get_dashboard(session, actor) -> DashboardOut`: `require_roles(SEE_DASHBOARD)` first, then the reads. Read the clock ONCE and pass `clock.today` to `inbox_service.calendar(session, actor, "day", clock.today)`, so `today`, the week and `jobs_today` agree. Week window: `monday = clock.today - timedelta(days=clock.today.weekday())`, `clock.midnight(monday)` to `clock.midnight(monday + timedelta(days=7))`. The router calls `count_inbox_poll(actor)` before the service, like the Inbox poll routes.

- [ ] **Step 1: Write the failing tests**

```python
def test_dashboard_shows_today_at_a_glance(...): ...
    # Mon 30 Nov: confirmed 10:00 today, cancelled 12:00 today, confirmed Tue -> jobs_today = [the 10:00 one]
    # one live request -> len(waiting_requests) == 1; one handoff chat -> len(handoffs) == 1
    # counts: new_chats_this_week, confirmed_bookings_this_week as set up

def test_today_and_week_follow_business_clock(...): ...
    # NOW = Mon 00:00 IST (= Sun 18:30 UTC). A job Sun 29 Nov 23:00 IST is NOT this week;
    # a job Mon 30 Nov 09:00 IST is in today and this week. body["today"] == "2026-11-30"

def test_staff_sees_the_dashboard(...): ...      # invited Staff -> 200
def test_technician_only_is_forbidden(...): ...  # Technician-only -> 403, code "forbidden"

def test_no_revenue_in_the_dashboard(...): ...
    # set(body) == {"timezone","today","jobs_today","waiting_requests","handoffs",
    #               "new_chats_this_week","confirmed_bookings_this_week"}
```

Chats get `created_at` from the database's REAL clock (`server_default=func.now()`), not the fixed clock: set `created_at` with an `update()` in these tests.

`check_get_dashboard` (this suite has NO fixed clock, so assert nothing about "today"): B has a live request (`_b_request`), a Handoff chat and a phoned-in job. A's answer holds none of B's ids (booking, conversation) and A's two counts are 0.

- [ ] **Step 2: Run** → FAIL (404 on the route).
- [ ] **Step 3: Implement** schemas, service, router; wire `main.py` and import-linter.
- [ ] **Step 4: Run** the new file, `test_tenant_isolation.py`, and `uv run lint-imports` → PASS, contracts kept.
- [ ] **Step 5: Export types:** the API-types command from Global Constraints. `conversation_id` is now required on `BookingRequestCard`: add it to the card fixtures in `BookingRequestCard.test.tsx`, `ConversationView.test.tsx`, `ChatPanel.test.tsx` (any that build a `Card`) → `npm run typecheck` passes.
- [ ] **Step 6: Commit** `feat(dashboard): GET /api/v1/dashboard reads through front doors (#40)`.

**Checkpoint (CORE):** stop and explain the request → `count_inbox_poll` → `get_dashboard` → front doors → `DashboardOut` path.

---

### Task 4: one Booking Request card, two homes (STANDARD)

**Files:**
- Modify: `frontend/src/components/BookingRequestCard.tsx`
- Test: `frontend/src/components/BookingRequestCard.test.tsx` (existing tests must still pass)

**Interfaces:**
- Produces: `export function BookingRequestDetails({ card, onSettled }: { card: Card; onSettled: (why: string) => void })` — today's `RequestDetails`, renamed and exported. The heading id AND the inline Technician select id come from `useId()` (no fixed `booking-request-heading` or `confirm-technician`). The ids inside the Change sheet and Decline dialog stay (only one opens at a time). `BookingRequestCard` (the chat loader) uses it unchanged.

- [ ] **Step 1: Write the failing test** `two cards have different heading ids`: render two `BookingRequestDetails` → the two `section` elements have different `aria-labelledby`.
- [ ] **Step 2: Run** `npx vitest run src/components/BookingRequestCard.test.tsx` → FAIL.
- [ ] **Step 3: Implement** the rename, export, and `useId`.
- [ ] **Step 4: Run** → all PASS.
- [ ] **Step 5: Commit** `refactor(frontend): export the Booking Request card view for the Dashboard (#40)`.

---

### Task 5: the Dashboard screen (STANDARD)

**Files:**
- Create: `frontend/src/components/Dashboard.tsx` (`"use client"`), `frontend/src/components/Dashboard.test.tsx`
- Modify: `frontend/src/app/app/page.tsx` (render `<SetupChecklist />` then `<Dashboard />`; update the header comment)
- Modify: `frontend/src/components/SetupChecklist.tsx` (non-Owner: `return null`, not "Coming soon."; update comment) and its test if it checks "Coming soon."

**Interfaces:**
- Note: mock `@/api/client` with both `GET` and `POST` for the Confirm test.
- Consumes: `GET /api/v1/dashboard` (`components["schemas"]["DashboardOut"]`), `useLoad`, `usePoll`, `BookingRequestDetails`, `BookingDetailSheet` (its `Row` is `CalendarBooking`, the same type as `jobs_today`), `LoadFailed`, `formatListTime`/`formatClockRange` from `@/lib/time`.
- Produces: `export function Dashboard()`.

Behaviour:
- Loading → 3 skeleton rows (no Skeleton component exists: `animate-pulse` divs, list has `aria-busy`). Failed → `LoadFailed`.
- Poll: `usePoll(..., { enabled: dashboard.status === "ready" })` every 5 s (like `InboxList.tsx`). The poll returns `false` and changes nothing if `signal.aborted`; else `dashboard.replace(data)`. `reconnecting` → "Reconnecting…" (`aria-live="polite"`, same markup as `InboxList`). A poll that lands just after a tap can show old data for one 5 s round; accepted (the next poll heals it, and the server refuses a second decision with a 409).
- Summary row (mock): "{n} Jobs today" → `/app/calendar`; "{n} Waiting"; "{n} Chats this week" → `/app/inbox`; "{n} Bookings this week" → `/app/calendar`.
- "Needs action": each waiting request = `BookingRequestDetails` with `key={card.booking_id}` (so a reordered list never hands one card's open sheet to another) + an "Open chat" link to `/app/inbox/{conversation_id}`; `onSettled(why)` sets ONE page message (`role="alert"`) and calls `dashboard.reload()`. Each Handoff row = a link to `/app/inbox/{conversation_id}` with "Needs human", preview, time.
- "Today": each job = a button (Service, Customer name or phone, time range) that opens `BookingDetailSheet`. Copy `CalendarView`'s pattern: keep only `selectedId` in state and read the row from the newest data. On any `onChanged` (a patch or `"reload"`): close the sheet and `dashboard.reload()`. A cancelled or completed job then leaves the list, which is correct.
- Nothing waiting, no Handoff, no job: "Nothing needs you right now."

- [ ] **Step 1: Write the failing tests** (mock `@/api/client` like `InboxList.test.tsx`; mock `usePermissions`)
  - `shows skeleton rows first, then the sections`
  - `two waiting requests each get their own card` (2 "Booking Request" headings, 2 Confirm buttons)
  - `a Handoff chat links to its conversation` (`href="/app/inbox/c1"`)
  - `tapping a job opens its detail sheet`
  - `shows no revenue` (no text matching `/revenue|earned|total/i`)
  - `polls every 5 s and shows new data` (fake timers, advance 5000 ms, second `GET` answer shows)
  - `a confirmed request leaves after reload` (Confirm POST → 200; next `GET` has no request → no card)
- [ ] **Step 2: Run** `npx vitest run src/components/Dashboard.test.tsx` → FAIL.
- [ ] **Step 3: Implement** `Dashboard.tsx`, then `page.tsx` and `SetupChecklist.tsx`.
- [ ] **Step 4: Run** the whole frontend suite `npx vitest run`, `npm run lint`, `npm run typecheck` → PASS.
- [ ] **Step 5: Look at it:** run the app (the `run` skill), log in as an Owner with one request, one Handoff chat and one job today; check light and dark at phone width.
- [ ] **Step 6: Commit** `feat(frontend): the Owner Dashboard (#40)`.

---

### Task 6: close the story

- [ ] Full backend suite + `uv run lint-imports` + `ruff check` (WSL); full frontend suite (PowerShell).
- [ ] `docs/learning/gaps.md`: mark rows 2026-12-14 and 2026-12-16 "passed 2026-12-16 (Epic 8 start quiz)".
- [ ] `_bmad-output/implementation-artifacts/sprint-status.yaml`: `8-1-owner-dashboard-shows-today-at-a-glance: done` (on this branch; main is protected).
- [ ] Opus whole-branch review, then mattpocock code-review, then PR "Closes #40".
