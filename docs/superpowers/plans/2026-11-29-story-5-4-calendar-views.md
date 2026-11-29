# Story 5.4 — Calendar day and week views Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task (CLAUDE.md: native build in this session). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/app/calendar` shows a day view (mobile default) and a week view (desktop default) of the Bookings. A Technician-only User sees only their own jobs. Tapping a block opens a Booking detail sheet: Owner and Staff get Cancel and Complete; a Technician gets it read-only.

**Architecture:** `bookings` owns the calendar read: `list_calendar` does the Role check, the "own Bookings only" filter (`accounts_service.assigned_bookings_filter`), the time window on the Business clock, and adds Service names (from `business`) and Technician emails (from `accounts`). `bookings` may not import `inbox`, so the Customer name and phone come through a callback, the same seam as `book_for_customer`. The route `GET /api/v1/calendar` lives in `inbox`, which passes its own Customer lookup. The frontend has one client component (`CalendarView`, which also holds the title row and "New booking") and one sheet (`BookingDetailSheet`).

**Tech Stack:** FastAPI, SQLAlchemy 2, Postgres 18, pytest + Testcontainers; Next.js 16, React, openapi-fetch, vitest + Testing Library, lucide icons.

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 5.4: Calendar day and week views". Rules: FR-26, FR-27, AR-7, UX-DR4, UX-DR6, UX-DR14, UX-DR25, UX-DR27, NFR-6, NFR-8 (same file). Also: the sheet must show the 409 `booking_state_changed` message (story 5.3 AC). GitHub issue #25.

## Global Constraints

- Work on branch `story/5-4-calendar-day-and-week-views` (main is protected). Create it before Task 1.
- Backend tests in WSL: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest ...`. Frontend tests in PowerShell: `cd frontend; npx vitest run <file>`. Commit with Windows git.
- Regenerate the API types after a backend route change: (WSL, backend) `uv run python -m app.export_openapi ../frontend/openapi.json`, then (PowerShell, frontend) `npm run gen:api`.
- Role check first, before any read (FR-10). A Technician-only User never gets another member's Booking, or that Booking's Customer name or phone, from the API (AR-7).
- The tenant filter lives in the repository base only (AD-3): every new query is a repository method. Every new endpoint gets an isolation check (FR-11).
- No Customer name or phone in logs or traces (AD-13).
- Times show in the Business timezone, never the viewer's (UX-DR4, AR-5). Time text is a range: "10:00 am – 11:00 am".
- Status colors (UX-DR6): confirmed and completed = emerald (`bg-brand-soft text-brand`), requested = amber (`bg-status-requested/10 text-status-requested`), expired / declined / cancelled = zinc (`bg-muted text-muted-foreground`). Every block has text AND an icon. Requested = `border-2 border-dashed border-status-requested` (UX-DR14).
- Works at 360 px wide (NFR-6): control rows use `flex flex-wrap gap-2`. Touch targets `min-h-11`.
- Desktop = the `lg` breakpoint (`(min-width: 1024px)`), the same as `AppShell`.

## Decisions this plan makes

- **Route:** `GET /api/v1/calendar?view=day|week&day=YYYY-MM-DD`, operation_id `get_calendar`, in `inbox/router.py`. `view` is required. `day` is optional (missing = the Business's today); allowed range 2000-01-01 to 2099-12-31, else 422 (a far date would overflow the date math). Responses 401, 403, 422.
- **Window:** day view = that day. Week view = Monday to Sunday of the week that holds `day`. From 00:00 Business time on the first day to 00:00 on the day after the last.
- **Which Bookings show:** a Booking shows when it STARTS inside the window: `window_start <= starts_at < window_end`. So every Booking is on exactly one day (its start day), and the query uses `ix_bookings_business_id_starts_at` for both bounds. A job that runs past midnight shows on its start day only.
- **States shown:** all six. Cancelled and declined jobs still show (zinc), so the team sees what happened.
- **Response `CalendarOut`:** `timezone: str`, `start: date` (first day shown), `days: int` (1 or 7), `bookings: list[CalendarBooking]` (by `starts_at`, then id). `CalendarBooking` = `booking_id, state: Literal[*BOOKING_STATES], starts_at, ends_at, price_paise, service_name, technician_email: str | None, customer_name: str | None, customer_phone: str | None`. `state` is a `Literal`, so the generated TypeScript type is the six-state union.
- **Who sees the Customer's name and phone (new data rule, NFR-8):** every User who may see the Booking sees its Customer's name and phone. Reason: the person doing or arranging the job must be able to call the Customer (user's choice, 2026-11-29). A Technician-only User sees them only for their own jobs, because the filter runs before the lookup and the lookup gets only the ids of the rows returned. The Customer detail sheet (history, delete) stays Owner-only.
- **The detail sheet keeps only the selected id.** It reads the Booking from the newest calendar data on each render. If the id is gone after a reload, the sheet closes.
- **After Cancel / Complete:** the page replaces that Booking's `state` from the POST answer (no reload). After a 409: show the server message in the sheet and reload the calendar; the sheet then shows the new state and no actions.
- **After "New booking":** `BookingSheet` gets an optional `onBooked?: () => void`, called when the POST returns `data` (phone-in answers 201). The Calendar passes `reload`.
- **The date anchor:** `CalendarView` keeps `anchor: string | null` = the day the User chose (null = the server's today; the browser's date is never used). Next / Previous: `anchor ?? data.start`, plus or minus 1 day (day view) or 7 days (week view). Today: `anchor = null`. A view switch keeps `anchor` unchanged. So Wed → Week → Day lands on Wed again.
- **The first view:** `view` starts as `null`. A mount effect sets it from `window.matchMedia("(min-width: 1024px)").matches` (no `matchMedia` → day, like `Composer.tsx:15`). While `view` is null: show the loading placeholder and fetch nothing. So the server render and the first browser render match, and a desktop User fetches once.

## Review Focus

1. A User with Staff + Technician sees ALL Bookings (Staff wins). Test in Task 1.
2. A job Sun 6 Dec 23:30 IST (ends Mon 00:30) is in the week starting 30 Nov only, never in the week starting 7 Dec. Test in Task 1.
3. A Technician-only answer never holds another member's job, nor that job's Customer phone. Test in Task 2.
4. A 409 on Cancel shows the server message, then the sheet shows the fresh state and no actions. Test in Task 5.
5. Wed day view → Week → Day comes back to Wed, not Mon. Test in Task 4.

---

### Task 1 (CORE): `bookings.list_calendar` — the window, the filter, the names

**Files:**
- Modify: `backend/app/modules/bookings/schemas.py` (add `CustomerFacts`, `CalendarBooking`, `CalendarOut`)
- Modify: `backend/app/modules/bookings/repository.py` (add `starting_between`)
- Modify: `backend/app/modules/bookings/service.py` (add `list_calendar`, `_calendar_window`; header comment)
- Modify: `backend/app/modules/business/repository.py` (`ServiceRepository.names_of`) and `business/service.py` (`service_names`; header comment)
- Modify: `backend/app/modules/accounts/repository.py` (`MembershipRepository.emails_of`) and `accounts/service.py` (`member_emails`; header comment)
- Test: `backend/tests/integration/test_calendar.py` (new; `pytestmark = pytest.mark.usefixtures("fixed_clock")`), `backend/tests/unit/test_calendar_window.py` (new)

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class CustomerFacts: name: str | None; phone: str | None`
  - `CalendarBooking(BaseModel)` and `CalendarOut(BaseModel)` with the fields in Decisions.
  - `BookingRepository.starting_between(self, start: datetime, end: datetime, technician_id: uuid.UUID | None) -> list[Booking]` — all states; `start <= starts_at < end`; `technician_id` given → only that Technician's rows; ordered by `starts_at, id`.
  - `ServiceRepository.names_of(self, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]` and `business_service.service_names(session, ids) -> dict[uuid.UUID, str]` — active AND inactive Services. No Role check (an internal helper for other modules, like `hours_on`).
  - `MembershipRepository.emails_of(self, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]` (join users) and `accounts_service.member_emails(session, membership_ids) -> dict[uuid.UUID, str]` — any membership of this Business, active or not.
  - `list_calendar(session: Session, actor: Actor, view: Literal["day", "week"], day: date | None, describe_customers: Callable[[set[uuid.UUID]], dict[uuid.UUID, CustomerFacts]]) -> CalendarOut`
  - `_calendar_window(view: Literal["day", "week"], day: date) -> tuple[date, int]` — (first day, number of days). Pure.

- [ ] **Step 1: Write the failing tests** (service level; `book`, `make_shop`, `owner_actor`, `member_actor`, `MON_10` from `booking_helpers`; a fake `describe_customers` records its argument and returns `{id: CustomerFacts("Asha", "9876543210")}` for each id). The Owner is also a Technician (`create_owner`), so any test with 2+ Technicians passes `technician_id=` to `book()`; get member ids with the `invite_member` fixture from `conftest.py`, not `membership_of`.
  - `test_day_view_shows_that_day_only` — jobs Mon 30 Nov 10:00 and Tue 1 Dec 10:00; `view="day", day=date(2026, 11, 30)` → one job; `start == date(2026, 11, 30)`, `days == 1`, `timezone == "Asia/Kolkata"`.
  - `test_week_view_runs_monday_to_sunday` — `day=date(2026, 12, 2)` (Wed) → `start == date(2026, 11, 30)`, `days == 7`; holds both jobs.
  - `test_missing_day_means_business_today` — `day=None` (fixed clock = Mon 30 Nov 00:00 IST) → `start == date(2026, 11, 30)`.
  - `test_late_sunday_job_stays_in_its_week` — insert a confirmed row directly (it is outside Working Hours): starts Sun 6 Dec 23:30 IST, ends Mon 7 Dec 00:30 IST. In week `day=date(2026, 12, 6)`: present. In week `day=date(2026, 12, 7)`: absent. In day `date(2026, 12, 7)`: absent.
  - `test_names_are_filled_in` — `service_name` = the helper Service's name, `technician_email` = the Owner's email (read it from the `users` table in the test), `customer_name == "Asha"`, `customer_phone == "9876543210"`.
  - `test_deactivated_service_keeps_its_name` — deactivate the Service after booking; the name still shows.
  - `test_cancelled_jobs_still_show` — after `cancel_booking`, the job is listed with `state == "cancelled"`.
  - `test_technician_only_sees_own_jobs` — two Technicians, one job each; `member_actor(tech_b)` with roles `{TECHNICIAN}` sees only tech B's job; `describe_customers` got only that job's customer id.
  - `test_staff_and_technician_sees_all` — roles `{STAFF, TECHNICIAN}` → both jobs.
  - Unit: `_calendar_window("week", date(2026, 12, 6)) == (date(2026, 11, 30), 7)`; `_calendar_window("week", date(2026, 11, 30)) == (date(2026, 11, 30), 7)`; `_calendar_window("day", d) == (d, 1)`.

- [ ] **Step 2: Run them; expect FAIL** (`ImportError: list_calendar`).
  Run: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest tests/integration/test_calendar.py tests/unit/test_calendar_window.py -v`

- [ ] **Step 3: Implement.** Order inside `list_calendar`: `require_roles(actor, Permission.SEE_OWN_BOOKINGS)` → `accounts_service.assigned_bookings_filter(actor)` → `tz = ZoneInfo(business_timezone)`; `day = day or _now().astimezone(tz).date()` (bookings' own clock, so `fixed_clock` works) → `_calendar_window` → window moments with `datetime.combine(..., time.min, tzinfo=tz)` → `starting_between` → ONE `service_names`, ONE `member_emails`, ONE `describe_customers` call, each with the set of ids from the rows → build `CalendarOut`. No lock (read only). No trace event (no write; and never names or phones).

- [ ] **Step 4: Run them; expect PASS.** Then the regression run: `uv run pytest tests/integration/test_*booking*.py tests/integration/test_free_slots.py tests/unit -v` → all pass.

- [ ] **Step 5: Commit** `feat(bookings): list_calendar with own-jobs filter (story 5.4)`

**CHECKPOINT** — stop; explain the callback seam and the filter to the user.

---

### Task 2 (CORE): `GET /api/v1/calendar` in inbox, plus isolation

**Files:**
- Modify: `backend/app/modules/inbox/repository.py` (`CustomerRepository.by_ids(ids: set[uuid.UUID]) -> list[Customer]`)
- Modify: `backend/app/modules/inbox/service.py` (add `calendar`; header comment)
- Modify: `backend/app/modules/inbox/router.py` (route; header comment)
- Modify: `backend/tests/integration/test_tenant_isolation.py` (add `check_get_calendar` to `ISOLATION_CHECKS`)
- Test: `backend/tests/integration/test_calendar_api.py` (new; `pytestmark = pytest.mark.usefixtures("fixed_clock")`)
- Regenerate: `frontend/openapi.json`, `frontend/src/api/schema.d.ts`

**Interfaces:**
- Consumes: `bookings_service.list_calendar`, `CustomerFacts`, `CalendarOut` (Task 1).
- Produces: `inbox_service.calendar(session, actor, view, day) -> CalendarOut`; route `GET /api/v1/calendar` with query `view: Literal["day", "week"]` and `day: Annotated[date | None, Query(ge=date(2000, 1, 1), le=date(2099, 12, 31))] = None`; frontend type `components["schemas"]["CalendarOut"]`.

- [ ] **Step 1: Write the failing tests**
  - `test_owner_gets_calendar` — Owner books Mon 30 Nov 10:00 IST by phone-in (`POST /api/v1/inbox/phone-bookings`, name "Asha", phone "9876543210"); `GET /api/v1/calendar?view=day&day=2026-11-30` → 200, one row, `customer_name == "Asha"`, `customer_phone == "+919876543210"` (or the stored form the phone-in test expects).
  - `test_technician_only_never_gets_other_jobs` — invite a Technician-only member (`invite_member` fixture); the Owner books one job for the Owner (`technician_membership_id` = Owner) with phone A and one for the member with phone B. The member's week answer holds only their job; the JSON text does not contain phone A.
  - `test_bad_view_is_422` — `view=month` → 422.
  - `test_far_day_is_422` — `day=0001-01-01` → 422.
  - `check_get_calendar` (isolation, real clock) — A and B each book their `_ready_shop` Slot. Call `GET /api/v1/calendar?view=week&day=<A's Slot date in IST>` as A. A's `booking_id` IS in the answer; B's is NOT.

- [ ] **Step 2: Run; expect FAIL** (404 on the route).

- [ ] **Step 3: Implement** `calendar` as one call to `bookings_service.list_calendar` with a local `describe_customers` that maps `by_ids` rows to `CustomerFacts(name, phone)`. Route: `responses={401: _ERROR, 403: _ERROR, 422: _ERROR}`.

- [ ] **Step 4: Run** `test_calendar_api.py` and `test_tenant_isolation.py`; expect PASS. Then regenerate the API types (Global Constraints) and check `CalendarBooking.state` is a union of six strings in `schema.d.ts`.

- [ ] **Step 5: Commit** `feat(inbox): GET /api/v1/calendar composes Customer names (story 5.4)`

**CHECKPOINT** — stop; the user predicts which module answers for a Technician's request.

---

### Task 3 (STANDARD): date helpers and the Booking status badge

**Files:**
- Modify: `frontend/src/lib/time.ts` (+ `time.test.ts`)
- Create: `frontend/src/components/BookingStatus.tsx` (+ `.test.tsx`)

**Interfaces:**
- Produces:
  - `addDays(isoDate: string, days: number): string` — `"2026-11-30", 7 → "2026-12-07"` (UTC math, like `formatDate`).
  - `localDate(iso: string, timeZone: string): string` — the Business-local `YYYY-MM-DD` of a moment.
  - `formatClockRange(startIso: string, endIso: string, timeZone: string): string` — `"10:00 am – 11:00 am"` (reuses `formatTimeRange`).
  - `type BookingState = components["schemas"]["CalendarBooking"]["state"]`; `BOOKING_BADGES: Record<BookingState, { label: string; icon: LucideIcon; className: string }>`; `<BookingStatus state={...} />` (a pill like `StatusBadge`).

- [ ] **Step 1: Failing tests** — `addDays` across a month end and a year end (`"2026-12-28", 7 → "2027-01-04"`) and backwards (`"2026-12-01", -1 → "2026-11-30"`); `localDate("2026-11-29T18:30:00Z", "Asia/Kolkata") === "2026-11-30"`; `formatClockRange("2026-11-30T04:30:00Z", "2026-11-30T05:30:00Z", "Asia/Kolkata") === "10:00 am – 11:00 am"`; `BookingStatus` renders the label and an `svg` for each state (labels: Confirmed, Requested, Completed, Cancelled, Declined, Expired).
- [ ] **Step 2: Run; expect FAIL.** `cd frontend; npx vitest run src/lib/time.test.ts src/components/BookingStatus.test.tsx`
- [ ] **Step 3: Implement.** `localDate` and `formatClockRange` reuse the private `partsIn`. Classes from Global Constraints. Icons: Confirmed `CircleCheck`, Requested `Clock`, Completed `CheckCheck`, Cancelled `CircleX`, Declined `Ban`, Expired `TimerOff`.
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(calendar): date helpers and booking status badge (story 5.4)`

---

### Task 4 (STANDARD): `CalendarView` — day/week, navigation, blocks

**Files:**
- Create: `frontend/src/components/CalendarView.tsx` (+ `.test.tsx`)
- Modify: `frontend/src/app/app/calendar/page.tsx` (stays a server component with `metadata`; renders only `<main><CalendarView /></main>`; header comment)
- Modify: `frontend/src/components/BookingSheet.tsx` (+ `.test.tsx`: optional `onBooked`)

**Interfaces:**
- Consumes: `GET /api/v1/calendar`, Task 3 helpers, `formatDate`, `BookingSheet`, `LoadFailed`.
- Produces: `CalendarView()` (no props). It holds `selectedId: string | null`; Task 5 adds the sheet.

- [ ] **Step 1: Failing tests** (mock `@/api/client` like `CustomerSheet.test.tsx`; stub `matchMedia` with `vi.stubGlobal`; wrap in `PermissionsProvider`)
  - `default view is day on mobile` — `matches` false → GET called once with `query: { view: "day" }` (no `day`).
  - `default view is week on desktop` — `matches` true → GET called once with `view: "week"`; never with `view: "day"`.
  - `shows a loading placeholder` — while GET is pending, an element with `aria-busy="true"` shows.
  - `next moves one day in day view and seven in week view` — after an answer with `start: "2026-11-30"`: day → `day: "2026-12-01"`; week → `day: "2026-12-07"`.
  - `today goes back to the server's today` — after Next, "Today" → GET with no `day`.
  - `a view switch keeps the chosen day` — day view, Next twice (anchor `2026-12-02`), "Week" → `day: "2026-12-02"`, then "Day" → `day: "2026-12-02"`.
  - `each day has a heading` — week answer → seven headings, the first "Mon, 30 Nov".
  - `a block shows time range, service, customer, and status` — "10:00 am – 11:00 am", "Fan repair", "Asha", "Confirmed".
  - `a requested block has a dashed border` — the block's class contains `border-dashed`.
  - `an empty day says so` — "No jobs." under each empty day.
  - `failed load shows LoadFailed with retry`.
  - `New booking reloads the calendar` — permissions with `use_inbox_and_bookings`; `onBooked` fired → GET called again. (In `BookingSheet.test.tsx`: `calls onBooked after a booking` — a phone-in POST answers `data` → `onBooked` called once.)
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.** State and the first view as in Decisions. While `view` is null, `CalendarView` renders only the placeholder. When `view` is set, it renders a child `CalendarBody({ view, anchor, ... })` that calls `useLoad(() => api.GET("/api/v1/calendar", { params: { query: { view, ...(anchor && { day: anchor }) } } }), [view, anchor])`. So no request runs before the view is known. Placeholder: `<div aria-busy="true" aria-label="Loading calendar" className="h-40 animate-pulse rounded-xl bg-muted" />`. Title row: `<h1>Calendar</h1>` + `<BookingSheet onBooked={reload} />`, in `flex flex-wrap`. Controls row (`flex flex-wrap gap-2`): Previous / Today / Next (`aria-label="Previous day"` / `"Previous week"` etc.) and Day / Week (`aria-pressed`). Group rows by `localDate(starts_at, timezone)` for each of `days` dates from `start`; each day = `<section aria-labelledby>` with an `<h2>` from `formatDate`. Week layout: `grid gap-3 lg:grid-cols-7`; stacked below `lg`. Block = a `<button>` (`min-h-11 w-full text-left rounded-md p-2`) with `BOOKING_BADGES[state].className`, plus the dashed border when requested.
- [ ] **Step 4: Run; expect PASS.** Also `BookingSheet.test.tsx`.
- [ ] **Step 5: Commit** `feat(calendar): day and week views (story 5.4)`

---

### Task 5 (CORE): `BookingDetailSheet` — details, Cancel, Complete, read-only for Technicians

**Files:**
- Create: `frontend/src/components/BookingDetailSheet.tsx` (+ `.test.tsx`)
- Modify: `frontend/src/components/CalendarView.tsx` (+ test: open it; apply `onChanged`)

**Interfaces:**
- Consumes: `POST /api/v1/bookings/{booking_id}/cancel` and `/complete` (story 5.3, answer `BookingOut`), `usePermissions()`, `formatSlot`, `formatClockRange`, `formatRupees` from `lib/money.ts`, `BookingStatus`.
- Produces: `BookingDetailSheet({ booking: CalendarBooking | null; timeZone: string; onClose: () => void; onChanged: (change: { booking_id: string; state: BookingState } | "reload") => void })`. Open when `booking` is not null.

- [ ] **Step 1: Failing tests**
  - `shows the details` — Service, date + time range, Customer name and phone, Technician email, Price (`formatRupees`), status badge.
  - `owner sees Cancel and Complete on a confirmed job` — permissions include `use_inbox_and_bookings`.
  - `technician-only sees no actions` — permissions `["see_own_bookings"]` → no "Cancel booking" and no "Mark completed" button.
  - `no actions on a job that is not confirmed` — state `cancelled` → no buttons.
  - `cancel asks to confirm, then posts and reports the new state` — AlertDialog "Cancel this booking?" → confirm → POST `/cancel` with the id → `onChanged({ booking_id, state: "cancelled" })`.
  - `complete posts and reports the new state` — no confirm dialog (not destructive).
  - `a 409 shows the server message and asks for a reload` — POST answers 409 with an envelope → `role="alert"` has its message; `onChanged("reload")`.
  - `a network error shows "Could not change the booking. Try again."`
  - In `CalendarView.test.tsx`: `after a 409 the sheet shows the fresh state` — the reload answers the job as `cancelled` → the open sheet shows "Cancelled", no action buttons, and still the 409 message. `the sheet closes when its job is gone` — the reload answers without that id → no dialog.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.** Controlled `<Sheet open={booking !== null} onOpenChange={(open) => !open && onClose()}>`. Actions show only when `use_inbox_and_bookings` AND `state === "confirmed"`. A `useRef` guard against double taps, as in `BookingSheet`. The message lives in the sheet and clears when another job opens (key the inner body on `booking_id`). In `CalendarView`: `booking = data.bookings.find((b) => b.booking_id === selectedId) ?? null`; `onChanged` with an object → `replace` (updater form) that row's state; `"reload"` → `reload()`.
- [ ] **Step 4: Run; expect PASS.** Then the whole frontend: `npx vitest run`, `npm run lint`, `npm run typecheck`.
- [ ] **Step 5: Commit** `feat(calendar): booking detail sheet with cancel and complete (story 5.4)`

**CHECKPOINT** — stop; walk the user through hide-vs-enforce (UX-DR27 vs AD-5).

---

### Task 6 (BOILERPLATE): finish

- [ ] Full backend suite in WSL: `uv run pytest` → all pass. Full frontend suite, lint, typecheck → all pass.
- [ ] Check at 360 px in the browser (run skill): both views, light and dark, as Owner and as a Technician-only member.
- [ ] Open the calendar once with the local stack, then find the `GET /api/v1/calendar` trace in Grafana Cloud (DoD "traces visible"); it has no names or phones.
- [ ] Set `5-4-calendar-day-and-week-views: done` in `_bmad-output/implementation-artifacts/sprint-status.yaml` on the story branch.
- [ ] One whole-branch review by an Opus subagent; fix the real findings.
- [ ] Open the PR with "Closes #25".
- [ ] Then `docs/agents/after-story.md` (Understanding Gate, hands-on task), and write `docs/learning/5-4.md` plus new glossary terms in `docs/learning/glossary.md`, like story 5.3.
