# Story 9.1 — A Technician sees their own jobs — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every logged-in User gets a Jobs page (`/app/jobs`) with only the confirmed Bookings assigned to them, with all the details of each job, a Call button, and an Open map button.

**Architecture:** A Booking keeps its own copy of the chat's address and problem (new nullable column `bookings.problem`). `bookings.list_own_jobs` always filters on the Actor's own membership id. The route lives in `inbox`, which gives `bookings` the Customer lookup as a callback, the same as the Calendar. The page is one client component on `useLoad`.

**Tech Stack:** FastAPI, SQLAlchemy, Alembic, Postgres; Next.js, openapi-fetch, Vitest, Playwright.

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 9.1". Issue #136. FR-32, FR-11, AR-2, AR-5, NFR-1, NFR-6, NFR-8, UX-DR4, UX-DR25, UX-DR31.

## Global Constraints

- Only state `confirmed`. Never requested, completed, cancelled, declined, expired.
- Window: `starts_at` < 00:00 Business time of (today + 8 days). That is today plus the next 7 days. No lower limit: every older confirmed job stays in the list. Earliest first.
- "Today" comes from `business_service.business_clock(session)`, never the server or browser date.
- The own-jobs filter is `actor.membership_id` for EVERY Role. Do not use `assigned_bookings_filter` (it returns None for Owner and Staff).
- `bookings` never imports `inbox`.
- No name, phone, address, or problem in a log or trace.
- Copy, word for word: `Not given`, `No jobs in the next 7 days.`, `Call`, `Open map`, `from ₹X`. A load failure uses the existing `LoadFailed`.
- Buttons are at least 44px high (`min-h-11`).
- Nav order: Dashboard · Inbox · Jobs · Calendar · More.
- Out of scope: Job Progress, step buttons (9.2), Customer messages (9.3), a backfill of old Bookings.
- Backend commands run in WSL: `wsl --cd "C:\Books\DataSense Community\Seva Desk\backend" -- bash -lc "uv run …"`. Frontend commands run in PowerShell in `frontend/`.

## Review Focus

1. The phone has weak signal and the reload fails when the Technician comes back from a call → the jobs already on screen stay, with a line that says the list may be old. They must not lose the address. (Task 4)
2. An address with `&`, `#`, a line break, or Hindi text → the map link carries the whole address. (Task 4)
3. A second booking in the same chat clears the chat's problem → the first job keeps its own problem. (Task 1)
4. A job from last week that nobody completed → still in the list, first. (Task 2)
5. A job at 00:00 on day 8, and the Business date near midnight UTC → the boundary follows the Business clock. (Task 2)

## Known limits (accepted)

- The Customer name is the stored `Customer.name`, the same as on the Calendar.
- The list has no page limit: the spec asks for every older confirmed job.
- "Open map" sends the address to Google Maps, only when the User taps it. The spec asks for this.

## Learning tags

| File | Tag |
|---|---|
| `backend/app/modules/bookings/service.py`, `repository.py` (own-jobs read) | CORE |
| `backend/app/modules/bookings/models.py`, `schemas.py` (problem copy) | CORE |
| `backend/app/modules/inbox/service.py`, `agent_chat.py`, `router.py` | STANDARD |
| `frontend/src/components/JobsView.tsx`, `src/lib/pages.ts` | STANDARD |
| migration `0017`, `openapi.json`, `schema.d.ts`, `app/jobs/page.tsx` | BOILERPLATE |

---

### Task 1 (CORE): A Booking keeps its own address and problem

**Files:**
- Create: `backend/migrations/versions/0017_booking_problem.py` (revision `0017`, down_revision `0016`)
- Modify: `backend/app/modules/bookings/models.py` (`Booking`), `schemas.py` (`BookingFor`, `RequestFor`), `service.py` (`_create_confirmed`, `create_request`)
- Modify: `backend/app/modules/inbox/agent_chat.py` (`lock_chat_for_request`), `service.py` (`chat_customer` in `create_conversation_booking`)
- Test: `backend/tests/integration/test_booking_job_details.py` (new)

**Interfaces — Produces:**
- `Booking.problem: Mapped[str | None]` (Text, personal data)
- `BookingFor(customer_id, conversation_id=None, address: str | None = None, problem: str | None = None)`
- `RequestFor.problem: str | None = None` (last field, so existing calls still work)

- [ ] **Step 1: Write the failing tests** (import `shop`, `fixed_clock`, `ready_chat`, `request`, `bookings_of`, `sql` from `test_booking_requests.py`; NOT the other `shop` in `conftest.py`; set `conversations.problem = 'Fan noise'`)

```python
def test_request_copies_address_and_problem(shop):
    ...  # after request(): [row] = bookings_of(chat)
    assert (row.address, row.problem) == (ADDRESS, "Fan noise")

def test_team_booking_from_chat_copies_address_and_problem(sign_up_owner):
    ...  # POST /api/v1/inbox/conversations/{chat}/bookings -> 201
    assert (row.address, row.problem) == (ADDRESS, "Fan noise")

def test_second_booking_round_keeps_first_jobs_problem(shop):
    # Regression: start_new_booking clears conversations.problem.
    ...  # request, then agent_chat.start_new_booking(session, chat), commit
    assert chat_row.problem is None
    assert booking_row.problem == "Fan noise"

def test_phone_booking_has_no_address_or_problem(sign_up_owner):
    ...  # POST /api/v1/inbox/phone-bookings -> 201
    assert (row.address, row.problem) == (None, None)
```

- [ ] **Step 2: Run** `uv run pytest tests/integration/test_booking_job_details.py -v`. Expected: FAIL, `Booking` has no attribute `problem`.
- [ ] **Step 3: Implement** the migration (add one nullable Text column; downgrade drops it), the model column, the two dataclass fields, and the copies. `_create_confirmed` writes `who.address` and `who.problem`. Update the "only on a Booking Request" comment above `address` in `models.py`.
- [ ] **Step 4: Run** the new file, then `test_booking_requests.py test_create_booking.py test_new_booking_round.py test_booking_race.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(bookings): keep the job's address and problem on the Booking`. **Checkpoint with the user.**

### Task 2 (CORE): `list_own_jobs`

**Files:**
- Modify: `backend/app/modules/bookings/repository.py`, `schemas.py`, `service.py` (also the file header list)
- Test: `backend/tests/integration/test_own_jobs.py` (new; `fixed_clock`, `FakeCustomers` style of `test_calendar.py`)

**Interfaces — Produces:**

```python
# repository.py, BookingRepository
def confirmed_jobs_before(self, technician_id: uuid.UUID, end: datetime) -> list[Booking]: ...  # by starts_at, id

# schemas.py
class JobOut(BaseModel):
    booking_id: uuid.UUID
    starts_at: datetime
    ends_at: datetime
    service_name: str
    price_paise: int
    customer_name: str | None
    customer_phone: str | None
    address: str | None
    problem: str | None

class JobsOut(BaseModel):
    timezone: str
    jobs: list[JobOut]  # earliest first

# service.py
OWN_JOBS_DAYS_AHEAD = 7
def list_own_jobs(
    session: Session,
    actor: Actor,
    describe_customers: Callable[[set[uuid.UUID]], dict[uuid.UUID, CustomerFacts]],
) -> JobsOut: ...
```

Order inside `list_own_jobs`: `require_roles(actor, Permission.SEE_OWN_BOOKINGS)`, then the rows, then the names for only those rows. With no rows, do not call the callback.

- [ ] **Step 1: Write the failing tests** ("now" = Mon 30 Nov 2026 00:00 IST, which is still 29 Nov in UTC; give `booking_helpers.book` two optional arguments, `address` and `problem`)

```python
def test_window_is_today_plus_seven_days_on_business_clock(...):
    # Mon 7 Dec 23:30 IST is in; Tue 8 Dec 00:00 IST is out.
    assert ids == [monday_10, last_minute]

def test_older_confirmed_job_stays_first(...):      # starts 9 days ago
    assert ids == [old_job, monday_10]

@pytest.mark.parametrize("state", ["requested", "declined", "expired", "completed", "cancelled"])
def test_other_states_are_not_listed(state, ...):   # with this member as Technician; requested gets expires_at
    assert ids == []

def test_owner_sees_only_their_own_jobs(...):       # Owner's job + a Technician's job
    assert owner_ids == [owners_job]

def test_staff_technician_sees_only_their_own_jobs(...):
    assert member_ids == [members_job]

def test_second_technician_job_never_reaches_first(...):
    assert ids == [mine]
    assert customers.asked == {customer_of(mine)}   # the other Customer is never looked up

def test_job_carries_every_detail(...):
    # service_name "Fan repair", price 49900, name, phone, address, problem; and None stays None
```

- [ ] **Step 2: Run** `uv run pytest tests/integration/test_own_jobs.py -v`. Expected: FAIL, no attribute `list_own_jobs`.
- [ ] **Step 3: Implement.** `end = clock.midnight(clock.today + timedelta(days=OWN_JOBS_DAYS_AHEAD + 1))`.
- [ ] **Step 4: Run** the file again, and `uv run lint-imports`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(bookings): list a User's own jobs`. **Checkpoint with the user.**

### Task 3 (STANDARD): `GET /api/v1/jobs`

**Files:**
- Modify: `backend/app/modules/inbox/service.py`, `router.py` (also both header comments)
- Modify: `backend/tests/integration/test_tenant_isolation.py` (`ISOLATION_CHECKS`)
- Regenerate: `frontend/openapi.json`, `frontend/src/api/schema.d.ts`
- Test: `backend/tests/integration/test_jobs_api.py` (new)

**Interfaces — Consumes:** `bookings_service.list_own_jobs`. **Produces:**
- `_customer_facts(session: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, CustomerFacts]` in `inbox/service.py`: the lookup moved out of `calendar`, now used by both.
- `service.own_jobs(session: Session, actor: Actor) -> JobsOut`
- `GET /api/v1/jobs`, `operation_id="get_jobs"`, responses 401 and 403, returns `JobsOut`

- [ ] **Step 1: Write the failing tests**

```python
def test_technician_gets_own_job_only(...):   # phone-in for the Owner (9876543210) and for the Technician
    assert [job["booking_id"] for job in body["jobs"]] == [techs_job]
    assert "9876543210" not in response.text
    assert body["timezone"] == "Asia/Kolkata"

def test_jobs_need_a_log_in(...):
    assert response.status_code == 401

def test_no_personal_data_in_logs_or_traces(caplog, spans, ...):
    # A job with name, phone, address, problem. caplog.at_level(logging.INFO); caplog.clear() and
    # spans.clear() just before the GET.
    # First prove the test can see something: the response HAS the 4 values, and a /api/v1/jobs span exists.
    # Then: none of the 4 values in str(vars(record)) of any record (values travel in extra={...},
    # not in caplog.text), nor in any span name, attribute, or event.
```

  In `test_tenant_isolation.py`, `check_get_jobs(owners)`: A and B each phone in a job; A's list has A's job and not B's. Add it to `ISOLATION_CHECKS`. The same-Business second Technician case is `test_technician_gets_own_job_only`; mark it `@pytest.mark.isolation` so the isolation suite runs it.

- [ ] **Step 2: Run** `uv run pytest tests/integration/test_jobs_api.py tests/integration/test_tenant_isolation.py -v`. Expected: FAIL (404, and the unlisted-route check).
- [ ] **Step 3: Implement** the service function and the route.
- [ ] **Step 4: Regenerate** the API files: `uv run python -m app.export_openapi ../frontend/openapi.json` (WSL), then `npm run gen:api` (PowerShell).
- [ ] **Step 5: Run** the two files, `test_calendar.py`, `test_calendar_api.py`, and `uv run pytest -m isolation`. Expected: PASS.
- [ ] **Step 6: Commit** `feat(inbox): add GET /api/v1/jobs`.

### Task 4 (STANDARD): The Jobs page

**Files:**
- Create: `frontend/src/components/JobsView.tsx`, `frontend/src/components/JobsView.test.tsx`, `frontend/src/app/app/jobs/page.tsx` (same shape as `calendar/page.tsx`, title `Jobs · SevaDesk`)
- Create: `frontend/src/lib/mapLink.ts`, `frontend/src/lib/mapLink.test.ts`
- Modify: `frontend/src/lib/pages.ts` and its test: the row comes with the page, because a test fails when a page has no row

**Interfaces — Produces:**
- `JobsView()` — no props
- `mapLink(address: string): string` → `https://www.google.com/maps/search/?api=1&query=` + `encodeURIComponent(address)`
- `PAGES` row `{ href: "/app/jobs", label: "Jobs", place: "tab", icon: Wrench }` between Inbox and Calendar; `landingPath` fallback `/app/jobs`

- [ ] **Step 1: Write the failing tests**

`mapLink.test.ts`: for `"Flat 4 & 5, #12 MG Road\nकोच्चि"`, `new URL(mapLink(a)).searchParams.get("query")` equals the input.

`JobsView.test.tsx` (mock `api.GET` as in `CalendarView.test.tsx`):
- `shows every detail of a job`: `Mon, 30 Nov`, `10:00 am – 11:00 am`, `Fan repair`, `Asha`, the phone, address, problem, and `from ₹499`.
- `missing name, phone, address and problem show Not given`: 4 times `Not given`; no `Call` link; no `Open map` link.
- `Call and Open map`: `Call` has `href="tel:+919876543210"`; `Open map` has the `mapLink` href, `target="_blank"`, `rel="noreferrer"`; both have class `min-h-11`.
- `two jobs: each Call link names its Customer` for screen readers (`aria-label` `Call Asha`; `Open map for Asha`; with no name, `Call customer` and `Open map for customer`). The visible text stays `Call` and `Open map`.
- `loading shows Skeleton rows`; `failed shows Try again, and a tap loads again`; `empty shows "No jobs in the next 7 days."`
- `coming back to the tab loads again`: the second answer has no jobs; dispatch `visibilitychange` with `document.visibilityState` = `visible`; the job disappears. With `hidden`, no new request.
- `a failed reload on return keeps the jobs`: the job stays, and a `status` line says `Could not update. This list may be old.` A later good reload removes the line.
- `two returns, the first answers before the second`: the second answer is on the screen at the end.
- `two returns, the second succeeds and then the first fails`: no "may be old" line.
- `a reload that hangs for 10 s` (fake timers): the jobs stay, and the "may be old" line shows.

`pages.test.ts`: tab lists become `Dashboard, Inbox, Jobs, Calendar, More` and `Jobs, Calendar, More`; `landingPath(TECHNICIAN)` is `/app/jobs`; `canOpen("/app/jobs", …)` is true for all Roles; the exact link list in `each tab links to its page` gains `/app/jobs`; `Staff can open all four tab pages` becomes five.

- [ ] **Step 2: Run** `npm test -- JobsView mapLink pages`. Expected: FAIL (modules missing).
- [ ] **Step 3: Implement.** First load and Try again use `useLoad`; both `failed` and `not_found` show `LoadFailed`. On return, call one named function inside `JobsView`, `refresh()` (Story 9.2 calls it too): if the list is ready, take `const put = jobs.reserve()`, call the GET, then `put(data)` on success, or set the "may be old" line on a failure (not on a 401). If the list is not ready, call `jobs.reload()`. `refresh()` also keeps its own counter ref (`const run = ++newest.current`): after the answer or the error, stop if `run !== newest.current`, before `put(data)` and before the line changes. `reserve()` alone is not enough: two refreshes would hold the same ticket. Abort the GET after 10 s and treat it as a failure. Draw each job as an `<article>` with a `<dl>`, like `BookingRequestCard`. Remove the listener on unmount.
- [ ] **Step 4: Update** the other tests and comments that name the old tabs or landing page: `AppShell.test.tsx`, `LoginForm.test.tsx`, `AcceptInviteForm.test.tsx`, the comment in `app/calendar/page.tsx`, the comment above `landingPath`.
- [ ] **Step 5: Run** `npm test`, `npm run lint`, `npm run typecheck`, `npm run build`, `npm run check:chat-size`. Expected: PASS.
- [ ] **Step 6: Commit** `feat(frontend): add the Jobs page and tab`.

### Task 5 (STANDARD): End-to-end proof and docs

**Files:**
- Modify: `frontend/e2e/journeys/uj1-book-and-confirm.e2e.ts`
- Modify: `README.md` (the app box in the diagram: Inbox · Jobs · Calendar · Settings), `_bmad-output/implementation-artifacts/sprint-status.yaml`

- [ ] **Step 1: Extend UJ-1** after "Confirmed" shows. The Owner is the one Technician, so the job is theirs:

```ts
// 7. The Owner opens Jobs: the job is there, with the address and problem from the chat.
await owner.goto("/app/jobs");
const job = owner.getByRole("article");
await expect(job).toContainText("12 MG Road, Kochi");
await expect(job).toContainText("AC not cooling");
await expect(job.getByRole("link", { name: "Call Asha" })).toBeVisible();
// Five tabs fit: nothing is wider than the screen (NFR-6; the phone projects are 360px wide).
expect(await owner.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
const more = owner.getByRole("link", { name: "More" }).filter({ visible: true });
const box = (await more.boundingBox())!;
expect(box.x + box.width).toBeLessThanOrEqual(owner.viewportSize()!.width);
```

- [ ] **Step 2: Run** the E2E stack (`docker compose -f docker-compose.yml -f docker-compose.e2e.yml up -d --build --wait caddy worker` in `infra/compose`), then `npx playwright test uj1`. Expected: PASS in all six projects.
- [ ] **Step 3: Run the full checks:** `uv run pytest --cov`, `ruff check .`, `ruff format --check .`, `lint-imports`, `npm test`.
- [ ] **Step 4: Update** the docs. Set `9-1-…: in-progress` and `epic-9: in-progress` when the build starts, and `9-1-…: done` before the merge.
- [ ] **Step 5: Commit** `test(e2e): the confirmed job shows on the Jobs page`.

### After the tasks

1. Whole-branch review by an Opus subagent, then the mattpocock code review.
2. `docs/agents/after-story.md`: Understanding Gate, hands-on task, `docs/learning/9-1.md`, glossary.
3. Pull request that closes #136.
