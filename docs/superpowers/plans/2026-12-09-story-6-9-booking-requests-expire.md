# Story 6.9: Booking Requests expire after 12 hours — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Booking Request that nobody confirms or declines within 12 hours expires: its Slot is free, an hourly sweep writes `state = 'expired'`, the Customer sees "Not confirmed. Please contact the business, or send a new request below.", and the Inbox row shows a zinc "Expired" badge.

**Architecture:** Expiry on read already exists (`bookings/status.py`: `is_live`, `status_of`; `_open_request`). This story adds the write side and the screens. A new `bookings/expiry.py` holds the sweep: a cross-tenant read (`system_scope("expiry_sweep")`) lists Businesses with due requests; the worker's hourly cron enqueues one `expire_requests` job per Business; each job runs in `tenant_scope(business_id)` and does ONE guarded `UPDATE … SET state='expired' WHERE state='requested' AND expires_at <= :now RETURNING conversation_id`, then bumps each chat's version. A confirm and a sweep on the same row cannot both win: both are guarded UPDATEs on `state = 'requested'`, so Postgres's row lock makes the second one see the new state and change 0 rows. The Chat Page's "no change" fast path never reads Postgres, so the snapshot also carries `booking_expires_at`; the page flips to the Expired copy by itself at that moment (the same trick as the Inbox card's countdown in 6.8).

**Tech Stack:** FastAPI, SQLAlchemy 2, Postgres, SAQ 0.26.5 (worker + cron), pytest (backend tests in WSL); Next.js, openapi-typescript, vitest (frontend tests in Windows PowerShell).

**Spec:** `_bmad-output/planning-artifacts/epics.md` Story 6.9 (line ~1364) and the "Notes for later stories (from Story 6.8)" line above it; `_bmad-output/planning-artifacts/ux-designs/ux-seva-desk-2026-11-01/EXPERIENCE.md` (Voice table line 62, "Inbox row"); AR-6, AR-14, AR-22, UX-DR6, UX-DR11, UX-DR21. GitHub issue #35.

## Global Constraints

- Customer copy, exact (EXPERIENCE.md Voice table): `Not confirmed. Please contact the business, or send a new request below.`
- Inbox badge: label `Expired`, zinc, with an icon (UX-DR6). Reuse `BOOKING_BADGES.expired` (`BookingStatus.tsx:24`); no new color or icon code.
- Request lifetime stays `REQUEST_TTL` (12 h, Story 6.6). No new constant.
- Sweep: hourly (AR-22). Cron string `"17 * * * *"` (minute 17, not :00).
- Tenant context: the cron uses `system_scope("expiry_sweep")` for its one cross-tenant read; each job gets `business_id` from its payload and runs in `tenant_scope` (AR-6).
- ONE expiry rule (AR-14): a new SQL helper `is_expired(now)` in `status.py` next to `is_live`. Every SQL "is this request overdue?" uses it.
- ONE clock: Business time comes from `business_service.business_clock(session).now` (tests replace `_now`). Only the cross-tenant listing (no Business yet) takes `now` as a parameter.
- The sweep is NOT a capacity write: an overdue request is already not live (`is_live`), so expiring it frees nothing that counts. No capacity lock; race safety rests on the guarded UPDATE's row lock (proved in Task 2).
- Every state write is a guarded UPDATE through the tenant base repository (AD-3). No raw SQL outside `core`.
- The entry point owns the transaction (AR-4): `expiry.expire_business` opens it; `expire_due_requests` never commits.
- No ids, names, phones or addresses in log lines or trace events (AD-13). Counts only.
- Backend tests: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest <path> -q`. Frontend: PowerShell, `cd frontend; npx vitest run <path>`.
- API types: `uv run python -m app.export_openapi ../frontend/openapi.json` (WSL, in backend), then PowerShell `cd frontend; npm run gen:api; npm run typecheck`.
- Lint: `uv run ruff check . && uv run lint-imports` (WSL, in backend) must stay green.

## Review Focus

1. **The Chat Page is open, the request passes `expires_at`, and the sweep has not run yet.** Polls hit the Redis fast path ("no change") and do not even re-render. Expect: the page shows the Expired copy at `expires_at` by itself. Pinned by `flips to the expired copy at expires_at` (Task 5).
2. **A Staff Confirm and the sweep hit the same request at once.** Expect: exactly one wins. Pinned by `test_confirm_holds_lock_sweep_waits_then_changes_nothing` and `test_sweep_holds_lock_confirm_waits_then_gets_409` (Task 2), which prove the second party really waits on the row lock.
3. **The sweep runs twice (two workers, a retry, the next hour).** Expect: the second run changes 0 rows and bumps no version. Pinned by `test_sweep_twice_changes_nothing_the_second_time` (Task 1).
4. **One Business's enqueue fails.** Expect: the cron still enqueues the other Businesses. Pinned by `test_sweep_cron_enqueues_one_job_per_business` (Task 3).
5. **The Customer asks again in the same chat after expiry** (before or after the sweep). Expect: the old request does not count toward the anti-hoarding limit. Pinned by the extended `test_expired_request_does_not_count` (Task 1).

Known limit (accepted): the "Expired" Inbox badge shows while the chat's newest Booking is expired. A phone-in Booking has no chat, so booking by phone does not clear it; a new request from the chat does.

---

## Learning tags (Story Map input)

| File | Tag | Why |
|---|---|---|
| `backend/app/modules/bookings/expiry.py` (new) | CORE | the sweep: cross-tenant list, per-Business job, guarded UPDATE |
| `backend/app/modules/bookings/status.py` | CORE | `is_expired`: the one SQL expiry rule |
| `backend/app/modules/bookings/repository.py` | CORE | `expire_due`, `businesses_with_due_requests`, `chat_badges` |
| `backend/app/core/repository.py` | CORE | `update_returning` (tenant filter on a returning UPDATE) |
| `backend/app/core/tenancy.py` | CORE | new allow-listed caller `expiry_sweep` |
| `backend/app/worker.py`, `backend/app/core/jobs.py` | STANDARD | hourly cron + one job per Business |
| `backend/app/modules/bookings/service.py`, `schemas.py` | STANDARD | `chat_booking`, `chat_request_badges` |
| `backend/app/modules/inbox/schemas.py`, `service.py`, `poll.py` | STANDARD | snapshot field, Inbox badge field |
| `frontend/src/lib/bookingState.ts` (new) | STANDARD | effective state on the client + the expiry timer |
| `frontend/src/components/ChatPanel.tsx`, `InboxList.tsx`, `lib/useLiveThread.ts` | STANDARD | copy, badge, wiring |
| `frontend/openapi.json`, `frontend/src/api/schema.d.ts` | BOILERPLATE | generated |

(No index or migration: the table is small for an hourly query; the spec does not ask for one.)

---

### Task 1: bookings — the sweep writes `expired` (CORE)

**Files:**
- Modify: `backend/app/core/repository.py` (new `TenantRepository.update_returning`)
- Modify: `backend/app/core/tenancy.py` (`SYSTEM_SCOPE_CALLERS` adds `"expiry_sweep"`)
- Modify: `backend/app/modules/bookings/status.py` (new `is_expired`; header comment names `expiry.py`)
- Modify: `backend/app/modules/bookings/repository.py` (new `BookingRepository.expire_due`, module function `businesses_with_due_requests`)
- Create: `backend/app/modules/bookings/expiry.py`
- Modify: `backend/tests/unit/test_capacity_writer_guard.py` header comment (line ~7): expire is not a capacity write, and why
- Test: `backend/tests/integration/test_expiry_sweep.py` (new); `backend/tests/integration/test_booking_status.py` (SQL vs Python agree on expired); `backend/tests/integration/test_booking_requests.py` (`test_expired_request_does_not_count`, line ~203: add a sweep step); `backend/tests/unit/test_tenancy.py`

**Interfaces:**
- Produces:
  - `is_expired(now: datetime) -> ColumnElement[bool]` (status.py) — `and_(Booking.state == "requested", Booking.expires_at <= now)`. Comment: the SQL twin of `status_of`'s expired rule.
  - `TenantRepository.update_returning(values: dict[str, object], returning: InstrumentedAttribute, *conditions: ColumnElement[bool]) -> list[Any]` — same tenant filter as `update_where`, plus `.returning(returning)`.
  - `BookingRepository.expire_due(now: datetime) -> list[uuid.UUID | None]` — `update_returning({"state": "expired"}, Booking.conversation_id, is_expired(now))`.
  - `businesses_with_due_requests(session: Session, now: datetime) -> list[uuid.UUID]` (module-level in `bookings/repository.py`) — `require_system_scope()` first; `select(Booking.business_id).where(is_expired(now)).distinct()`.
  - `bookings/expiry.py`:
    - `expire_due_requests(session: Session) -> int` — inside a tenant scope; `now = business_service.business_clock(session).now`; `expire_due(now)`; `mark_conversation_changed` once per distinct non-None chat id; one trace event `"booking.expired"` with `{"count": n}`; returns n. No commit, no Role check (a system job, like `create_request`). Comment: not a capacity write (Global Constraints).
    - `due_businesses(now: datetime) -> list[uuid.UUID]` — entry point: own `Session(get_engine())`, `system_scope("expiry_sweep")`, read only.
    - `expire_business(business_id: uuid.UUID) -> int` — entry point: `tenant_scope(business_id), Session(get_engine()) as session, session.begin()`, then `expire_due_requests(session)`.

- [ ] **Step 1: Write the failing tests** in `test_expiry_sweep.py`. Reuse `shop`, `ready_chat`, `request`, `sql` (`test_booking_requests.py`), `fixed_clock`/`NOW` (`booking_helpers.py`) and `move_clock` (`test_price_quotes.py`). Make a request due with `move_clock(monkeypatch, expires_at + timedelta(minutes=1))`, or set one row's `expires_at` with `sql(...)`. Tell the user the behaviour before each one.
  - `test_sweep_marks_only_due_requests_expired`: one due request, one not due, one confirmed with a past `expires_at` → `expire_business(biz) == 1`; states `expired`, `requested`, `confirmed`.
  - `test_sweep_bumps_the_chat_version`: `read_version(biz, chat)` is higher after the sweep (pattern: `test_booking_versions.py`).
  - `test_sweep_twice_changes_nothing_the_second_time`: second `expire_business` returns 0, version unchanged.
  - `test_sweep_touches_only_its_own_business`: A and B each have a due request; `expire_business(A)` → A expired, B still `requested`.
  - `test_due_businesses_lists_each_business_once`: A has 2 due, B 1 due, C only an open one. The test DB is shared across tests, so: `result = due_businesses(now)`; `assert {A, B} <= set(result)`, `C not in result`, `len(result) == len(set(result))`.
  - `test_due_query_needs_system_scope`: `businesses_with_due_requests(session, now)` outside a scope raises `SystemScopeRequired`.
  - `test_booking_status.py`: add a check that `is_expired(now)` selects exactly the rows `status_of(...).state == "expired"` for `requested` rows.
  - `test_booking_requests.py::test_expired_request_does_not_count`: after the new request is saved, run `expire_business(biz)` and assert `chat_booking_state` is still `"requested"` (the new one).
  - Unit, `test_tenancy.py`: `test_expiry_sweep_is_an_allowed_caller`.

- [ ] **Step 2: Run** those four files → FAIL (import errors).

- [ ] **Step 3: Implement** the Interfaces above. Comments: why one guarded UPDATE is race-safe; why the cross-tenant read is allow-listed; why the version bump is needed (the poll's fast path).

- [ ] **Step 4: Run** the four files plus `tests/integration/test_booking_requests.py tests/integration/test_tenant_repository.py tests/unit/test_capacity_writer_guard.py` → PASS. Then lint.

- [ ] **Step 5: Commit** `feat(bookings): hourly sweep writes expired with one guarded update (story 6.9)`. **CHECKPOINT** (CORE task).

---

### Task 2: Confirm vs sweep — only one wins (CORE)

**Files:**
- Test: `backend/tests/integration/test_expiry_race.py` (new). No production code expected; if a test fails, fix the root cause in Task 1's code (superpowers:systematic-debugging).

**Interfaces:**
- Consumes: `expiry.expire_business`, `expiry.expire_due_requests`, `bookings_service.confirm_request(session, actor, booking_id, technician_id)`, `BookingStateChanged`.

- [ ] **Step 1: Write the tests.** Follow `test_booking_race.py:72-82` / `test_booking_requests.py:238-243`: the MAIN thread holds the first transaction open; the second party runs in a thread; `thread.join(timeout=1)`; `assert thread.is_alive()` (proof it waits on the row lock); commit; `thread.join(10)`. No Events. Clock: `fixed_clock` (NOW is before `expires_at`, so confirm sees a live request).
  - Clock rule: `monkeypatch` changes the clock for the whole process. So the main thread acts FIRST with its clock, and only then does the test move the clock and start the thread. Each party has already read its own "now" when the clock moves.
  - `test_confirm_holds_lock_sweep_waits_then_changes_nothing`: under `fixed_clock`, main runs `confirm_request` in an open transaction (not committed; row lock held). Then `move_clock(monkeypatch, expires_at + 1 min)`. Thread runs `expire_business(biz)` and stores its result. Assert alive after 1 s, commit main, join; result 0; state `confirmed`.
  - `test_sweep_holds_lock_confirm_waits_then_gets_409`: `move_clock` to `expires_at + 1 min`; main runs `expire_due_requests` in its own `tenant_scope` + open transaction (not committed; row lock held). Then `move_clock` back to NOW. Thread runs `confirm_request` in its own transaction and stores the exception. Its `_live_request_or_raise` reads the committed row (still `requested` under READ COMMITTED), then blocks in the guarded UPDATE. Assert alive after 1 s, commit main, join; the thread got `BookingStateChanged` naming `expired`; state `expired`.
  - Every thread body wraps its work in try/except and stores the result or exception, so a failure shows in the main thread.

- [ ] **Step 2: Run** `tests/integration/test_expiry_race.py` → PASS (the guard already holds).

- [ ] **Step 3: Commit** `test(bookings): confirm and expiry race, one wins (story 6.9)`. **CHECKPOINT** (CORE task).

---

### Task 3: worker — hourly cron, one job per Business (STANDARD)

**Files:**
- Modify: `backend/app/core/jobs.py` (`EXPIRE_REQUESTS_JOB = "expire_requests"`, `EXPIRY_SWEEP_CRON = "17 * * * *"`, `EXPIRY_JOB_TIMEOUT_SECONDS = 60`)
- Modify: `backend/app/worker.py` (`sweep_expired_requests` cron, `expire_requests` job)
- Test: `backend/tests/integration/test_worker_health.py` (schedule test), `backend/tests/unit/test_expiry_jobs.py` (new)

**Interfaces:**
- Consumes: `expiry.due_businesses(now)`, `expiry.expire_business(business_id)`, `core.jobs.enqueue`, `job_context`, `job_span`.
- Produces:
  - worker.py imports `from app.core.jobs import enqueue, ...` and `from app.modules.bookings import expiry`, so tests can monkeypatch `worker.enqueue` and `worker.expiry.<fn>`.
  - `async def sweep_expired_requests(ctx: dict) -> None` — in `job_span("expiry_sweep", None, None)`: `ids = await asyncio.to_thread(expiry.due_businesses, datetime.now(UTC))` (the one place with no Business clock: comment why); for each id, `await enqueue(EXPIRE_REQUESTS_JOB, key=f"expire_requests:{id}", timeout=EXPIRY_JOB_TIMEOUT_SECONDS, business_id=str(id), **job_context())`. A False result is logged by `enqueue`; the loop goes on. One log line `"expiry sweep enqueued"` with `{"businesses": len(ids)}`.
  - `async def expire_requests(ctx: dict, *, business_id: str, traceparent: str | None = None, request_id: str | None = None) -> None` — in `job_span("expire_requests", traceparent, request_id)`: `n = await asyncio.to_thread(expiry.expire_business, uuid.UUID(business_id))`; log `"requests expired"` with `{"count": n}`.
  - `settings["functions"]` includes `expire_requests`; `settings["cron_jobs"]` includes `CronJob(sweep_expired_requests, cron=EXPIRY_SWEEP_CRON, timeout=EXPIRY_JOB_TIMEOUT_SECONDS)`. Comment: SAQ's default 10 s is too short for a DB read under load, and a `to_thread` thread cannot be stopped; both writes are guarded, so a rerun is safe.

- [ ] **Step 1: Write the failing tests.** Unit tests import `app.worker` only after `monkeypatch.setenv("DATABASE_URL", ...)`, `monkeypatch.setenv("REDIS_URL", ...)`, `get_settings.cache_clear()` (pattern: `test_jobs.py:27-31`).
  - `test_worker_settings_schedule_expiry_sweep` (in `test_worker_health.py`): a cron job with `function is worker.sweep_expired_requests`, `cron == "17 * * * *"`; `"expire_requests"` in the function names.
  - `test_sweep_cron_enqueues_one_job_per_business` (unit, `asyncio.run`): monkeypatch `worker.expiry.due_businesses` → `[A, B]` and `worker.enqueue` → a fake that records calls and returns False for A. Assert two calls, each `job_name == "expire_requests"`, `key == f"expire_requests:{id}"`, `business_id == str(id)`.
  - `test_expire_job_runs_for_its_business` (unit): monkeypatch `worker.expiry.expire_business` to record args and return 2; run `expire_requests({}, business_id=str(A))`; assert it got `uuid.UUID(A)`.

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** the two files and `tests/unit/test_jobs.py` → PASS; lint.

- [ ] **Step 5: Commit** `feat(worker): hourly expiry sweep enqueues one job per Business (story 6.9)`.

---

### Task 4: API — snapshot expiry time and the Inbox badge (STANDARD)

**Files:**
- Modify: `backend/app/modules/bookings/schemas.py` (new `ChatBooking`, `BookingBadge`)
- Modify: `backend/app/modules/bookings/repository.py` (`chats_with_open_request` → `chat_badges`)
- Modify: `backend/app/modules/bookings/service.py` (new `chat_booking`; `chat_booking_state` calls it; `chats_with_open_request` → `chat_request_badges`)
- Modify: `backend/app/modules/inbox/schemas.py` (`ChatSnapshot.booking_expires_at`; `InboxRow.booking_request: bool` → `booking_badge`)
- Modify: `backend/app/modules/inbox/poll.py`, `backend/app/modules/inbox/service.py` (`list_inbox`, `_row`)
- Test (new tests): `backend/tests/integration/test_chat_poll.py`, `test_inbox_list.py`
- Test (exact snapshot / renamed field, must update): `test_agent_fallback.py:77`, `test_chat_poll.py:47`, `test_inbox_reply.py:233` and `:257`, `test_tenant_isolation.py:329` and `:365`, `test_inbox_list.py:93`, `test_request_decisions.py:~242`, `test_request_decisions_api.py:~190`
- Then regenerate `frontend/openapi.json` and `frontend/src/api/schema.d.ts`.

**Interfaces:**
- Produces:
  - `ChatBooking(BaseModel)`: `state: BookingState`, `expires_at: datetime | None` (set ONLY when `state == "requested"`).
  - `bookings_service.chat_booking(session, conversation_id) -> ChatBooking | None` — newest Booking of the chat, effective state by `status_of`. `chat_booking_state` returns its `.state` or None (the Agent keeps using it).
  - `BookingBadge = Literal["requested", "expired"]` (in `bookings/schemas.py`).
  - `BookingRepository.chat_badges(conversation_ids, now) -> dict[uuid.UUID, BookingBadge]` — chats with an open request (`_open_request`) → `"requested"`; for the others, the chat's newest Booking (`DISTINCT ON (conversation_id) … ORDER BY conversation_id, id DESC`) whose effective state is expired (`state == 'expired'` OR `is_expired(now)`) → `"expired"`. At most two queries.
  - `bookings_service.chat_request_badges(session, conversation_ids: set[UUID]) -> dict[UUID, BookingBadge]` — empty input → `{}` with no query; no Role check (caller checked).
  - `ChatSnapshot.booking_expires_at: datetime | None`; `InboxRow.booking_badge: BookingBadge | None` (comment: derived on read, AD-10). Both are required fields in the generated TS types.

- [ ] **Step 1: Write the failing tests.**
  - `test_chat_poll.py::test_snapshot_carries_request_expiry`: with an open request, `booking_state == "requested"` and `booking_expires_at` == its `expires_at`; after a confirm, `booking_expires_at is None`.
  - `test_inbox_list.py::test_inbox_badge_requested_expired_or_none`: chat 1 open → `"requested"`; chat 2 due but unswept → `"expired"`; chat 3 swept → `"expired"`; chat 4 no Booking → `None`; chat 5 expired then a new open request → `"requested"`.
  - Update every file in the "must update" list.

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement**; regenerate API types. **Step 4: Run** every file in this task's Test lines + `test_agent_slots.py test_booking_requests.py` → PASS; lint. `npm run typecheck` fails on the frontend until Task 5 (expected).

- [ ] **Step 5: Commit** `feat(inbox): snapshot expiry time and Requested/Expired badge (story 6.9)`.

---

### Task 5: frontend — Expired copy on the Chat Page, Expired badge in the Inbox (STANDARD)

**Files:**
- Create: `frontend/src/lib/bookingState.ts` + `bookingState.test.ts`
- Modify: `frontend/src/components/ChatPanel.tsx` (+ `ChatPanel.test.tsx`, incl. the fixture at line ~667)
- Modify: `frontend/src/lib/useLiveThread.ts` (the hand-built snapshot at lines ~112-116 keeps `booking_expires_at` like `booking_state`) (+ `useLiveThread.test.ts` lines ~22, ~102)
- Modify: `frontend/src/components/InboxList.tsx` (+ `InboxList.test.tsx`)
- Must update fixtures: `src/lib/chatPoll.test.ts` (lines 25, 47, 51, 56, 109: add `booking_expires_at: null`), `src/lib/inboxList.test.ts:9` and `InboxList.test.tsx:17` (`booking_request` → `booking_badge: null`). Find any others with `grep -rn "booking_request\|booking_state:" frontend/src`.

**Interfaces:**
- Produces:
  - `chatBookingState(state: BookingState | null, expiresAtIso: string | null, now: Date): BookingState | null` — `"requested"` with `expiresAt <= now` → `"expired"`; else `state`.
  - `useExpiryFlip(expiresAtIso: string | null): Date` — returns "now"; if `expires_at` is in the future, schedules ONE `setTimeout` to re-render at it (cleared on change/unmount); no timer when null or already past. Comment: a "no change" poll does not re-render, so this timer is the only way the page learns; it is not a poll (the usePoll rule stays).
  - `EXPIRED_TEXT = "Not confirmed. Please contact the business, or send a new request below."` exported from `ChatPanel.tsx`.
  - Inbox: `booking_badge === "requested"` → existing `BookingRequestBadge`; `"expired"` → `<BookingStatus state="expired" />` (existing component).

- [ ] **Step 1: Write the failing tests.**
  - `bookingState.test.ts`: requested + future → requested; requested + past or equal → expired; confirmed + past → confirmed; null → null.
  - `ChatPanel.test.tsx` (reuse the "Request sent banner" helper, line ~659): `shows the expired copy when the snapshot says expired`; `flips to the expired copy at expires_at` (fake timers: requested, expires 1 min ahead → SENT text; advance 61 s → `EXPIRED_TEXT`, SENT gone); `keeps the composer usable after expiry` (the message box is enabled).
  - `useLiveThread.test.ts`: the take-over rebuild keeps `booking_expires_at`.
  - `InboxList.test.tsx`: `booking_badge: "expired"` shows "Expired" and not "Booking Request"; `"requested"` shows "Booking Request".

- [ ] **Step 2: Run** `npx vitest run src/lib/bookingState.test.ts src/components/ChatPanel.test.tsx src/lib/useLiveThread.test.ts src/components/InboxList.test.tsx` → FAIL.

- [ ] **Step 3: Implement.** ChatPanel: `const now = useExpiryFlip(snapshot?.booking_expires_at ?? null)`; `const booking = chatBookingState(snapshot?.booking_state ?? null, snapshot?.booking_expires_at ?? null, now)`; the existing status `<p>` shows `REQUEST_SENT_TEXT` for `requested`, `EXPIRED_TEXT` for `expired`, else "".

- [ ] **Step 4: Run** the full frontend suite `npx vitest run`, `npm run typecheck`, `npm run lint` → PASS. Chat Page bundle stays ≤ 200 KB.

- [ ] **Step 5: Commit** `feat(chat): expired request copy and Inbox Expired badge (story 6.9)`.

---

### Task 6: wrap-up

- [ ] Full backend suite in WSL `uv run pytest -q` and lint; full frontend `npx vitest run`, typecheck, lint → all PASS.
- [ ] `epics.md`: add "Notes for later stories (from Story 6.9)": the sweep is in `bookings/expiry.py` (not a capacity write); `is_expired` is the one SQL expiry rule; the Chat Page flips on `booking_expires_at`; the Expired badge follows the chat's newest Booking (phone-in Bookings do not clear it).
- [ ] `sprint-status.yaml`: `6-9-booking-requests-expire-after-12-hours: done` (on this branch, before merge).
- [ ] Commit `docs: story 6.9 notes and status`.
