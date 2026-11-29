# Story 5.3 — Cancel and complete Bookings Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task (CLAUDE.md: native build in this session). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An Owner or Staff member cancels a `confirmed` Booking (its Slot becomes free again) or marks it `completed`; a second change to the same Booking is refused with a clear message.

**Architecture:** `bookings` owns Booking state (AR-15). One private helper, `_move_state`, does every state change: Role check, capacity lock, then ONE guarded `UPDATE bookings SET state = :to WHERE id = :id AND state = :from` (AR-14). If 0 rows changed, it looks the Booking up: missing → 404, other state → 409 `BookingStateChanged`. Two thin public doors, `cancel_booking` and `complete_booking`, call it. Two POST routes expose them. No UI in this story: the Cancel and Complete buttons come with the Booking detail sheet in story 5.4 (its AC lists them).

**Tech Stack:** FastAPI, SQLAlchemy 2 (`update()` + `rowcount`), Postgres 18, pytest + Testcontainers, threads for the race test.

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 5.3: Cancel and complete Bookings". Rules: FR-27, AR-14, AR-15 (same file, lines ~67, 111–112).

## Global Constraints

- Backend tests run in WSL: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest ...`. Commit with Windows git.
- Services never commit; the request owns the transaction (AD-15).
- Lock order (AD-15): Role check → `take_capacity_lock()` → rows. A cancel frees capacity, so it is a capacity write and takes the lock (AR-14: "Every capacity write runs in `bookings` under `pg_advisory_xact_lock`").
- Allowed moves (AR-15): `confirmed → cancelled`, `confirmed → completed`. Nothing else.
- The tenant filter lives in the repository base only (AD-3). A guarded UPDATE must go through it.
- Trace event per write, no personal data (DoD): `booking.state_changed` with `{"from": "confirmed", "to": <state>}`.
- Who may do it: `Permission.USE_INBOX_AND_BOOKINGS` (Owner, Staff). A Technician-only User gets 403 before any lookup.

## Decisions this plan makes

- **Routes:** `POST /api/v1/bookings/{booking_id}/cancel` and `POST /api/v1/bookings/{booking_id}/complete`. 200 + `BookingOut`. operation_ids `cancel_booking`, `complete_booking`. Responses 401, 403, 404, 409, 422. POST (not PATCH with a body): each is one named action, like `take-over` in inbox.
- **409 shape:** `BookingStateChanged(current_state)` → code `booking_state_changed`, message `f"This Booking is {current_state} now, so it can't be changed. Refresh to see the latest."`.
- **Past or future does not matter.** A Booking can be completed before its time or cancelled after it. The spec is silent; we add no time rule (YAGNI).
- **`_to_out(row: Booking) -> BookingOut`** replaces the inline `BookingOut(...)` in `_create_confirmed`. Two callers now, so one builder.

## Review Focus

1. Another Business's Booking id → 404, never 409 (409 would leak "it exists"). Test in Task 1 + isolation checks in Task 3.
2. A `requested` Booking (Epic 6) → 409 refused: only `confirmed` may move. Test in Task 1.
3. Cancel and complete at the same moment → exactly one wins, the other gets 409. Test in Task 2.
4. Technician-only User with an unknown id → 403, not 404 (no existence leak). Test in Task 3.
5. A cancelled Booking no longer blocks its Technician for a new booking at that time. Test in Task 1 (re-book the freed Slot succeeds).

---

### Task 1 (CORE): the guarded state move in `bookings`

**Files:**
- Modify: `backend/app/core/repository.py` (add `update_where` next to `delete_where`)
- Modify: `backend/app/modules/bookings/repository.py` (add `move_state`)
- Modify: `backend/app/modules/bookings/service.py` (add `BookingStateChanged`, `_to_out`, `_move_state`, `cancel_booking`, `complete_booking`; header comment)
- Test: `backend/tests/integration/test_booking_state.py` (new; `pytestmark = pytest.mark.usefixtures("fixed_clock")`)

**Interfaces:**
- Produces:
  - `TenantRepository.update_where(self, values: dict[str, object], *conditions: ColumnElement[bool]) -> int` — one UPDATE with the tenant filter added; returns rowcount.
  - `BookingRepository.move_state(self, booking_id: uuid.UUID, from_state: str, to_state: str) -> bool` — True when the row moved.
  - `class BookingStateChanged(AppError)` with `__init__(self, current_state: str)`, status 409.
  - `cancel_booking(session: Session, actor: Actor, booking_id: uuid.UUID) -> BookingOut`
  - `complete_booking(session: Session, actor: Actor, booking_id: uuid.UUID) -> BookingOut`

- [ ] **Step 1: Write the failing tests** (service level, with `owner_actor`, `book`, `make_shop`, `MON_10` from `booking_helpers`; each test opens `Session(get_engine())`, `session.begin()`, `tenant_scope(business_id)` and commits like the race test)

  - `test_cancel_frees_the_slot` — book MON_10 `confirmed`; MON_10 not in `list_free_slots`; `cancel_booking` → `.state == "cancelled"`; after commit MON_10 IS in `list_free_slots`.
  - `test_cancelled_slot_can_be_booked_again` — after cancel, `book_for_customer` at MON_10 returns `state == "confirmed"` (the Technician is free too).
  - `test_complete_marks_completed` — `complete_booking` → `.state == "completed"`; DB row state is `"completed"`.
  - `test_second_change_is_refused` — parametrize `(first, second)` over `(cancel, cancel)`, `(cancel, complete)`, `(complete, cancel)`, `(complete, complete)`: second raises `BookingStateChanged` with `status_code == 409`; DB state is still the first result.
  - `test_requested_booking_is_refused` — `book(..., "requested", expires_at=NOW + HOUR)`; `cancel_booking` raises `BookingStateChanged`; state stays `"requested"`.
  - `test_unknown_booking_is_404` — `cancel_booking(..., uuid.uuid7())` raises `NotFound`.

- [ ] **Step 2: Run** `uv run pytest tests/integration/test_booking_state.py -v` → FAIL (`cancel_booking` not defined).

- [ ] **Step 3: Implement.**
  - `update_where`: `update(self.model).where(self.model.business_id == current_business_id(), *conditions).values(**values)`; return `.rowcount`.
  - `move_state`: `update_where({"state": to_state}, Booking.id == booking_id, Booking.state == from_state) == 1`.
  - `_move_state(session, actor, booking_id, to_state)`: `require_roles(actor, Permission.USE_INBOX_AND_BOOKINGS)` → `take_capacity_lock()` → `move_state(booking_id, "confirmed", to_state)`. If False: `row = repo.get(booking_id)`; `None` → `NotFound()`; else `BookingStateChanged(row.state)`. If True: add the trace event, then `repo.get_or_raise(booking_id)` and return `_to_out(row)`. Note: the ORM may hold a stale copy of the row; read it with `populate_existing` (or `session.expire_all()` before the read) so `state` is fresh.
  - Comment the "why": the WHERE on `state` makes the check and the write one step, so no other request can sneak in between them.

- [ ] **Step 4: Run** the same tests → PASS. Then run `uv run pytest tests/integration/test_phone_booking.py tests/integration/test_create_booking.py -q` → PASS (the `_to_out` refactor broke nothing).

- [ ] **Step 5: Commit** `feat(bookings): cancel and complete a confirmed Booking with a guarded update (story 5.3)`.

**CHECKPOINT** — stop; explain the guarded UPDATE to the user.

### Task 2 (CORE): two changes at the same moment

**Files:**
- Test: `backend/tests/integration/test_booking_state.py`

- [ ] **Step 1: Write** `test_cancel_and_complete_at_once_one_wins` — like `test_two_users_book_the_last_slot_one_wins`: session 1 runs `cancel_booking` and does NOT commit; a thread runs `complete_booking` on the same id; `thread.join(timeout=1)`; assert it is still alive (waiting); commit session 1; join. Assert the thread got `BookingStateChanged` and the DB state is `"cancelled"`.
- [ ] **Step 2: Run** it → PASS (Task 1 already guards).
- [ ] **Step 3: Prove it can fail.** Remove `Booking.state == from_state` from `move_state` for a moment. Run → FAIL (the thread "wins" and overwrites to `completed`). Put the condition back. Run → PASS.
- [ ] **Step 4: Commit** `test(bookings): cancel and complete at once, exactly one wins (story 5.3)`.

**CHECKPOINT** — stop; explain why the second UPDATE waits and then matches 0 rows.

### Task 3 (STANDARD): the HTTP routes

**Files:**
- Modify: `backend/app/modules/bookings/router.py` (two routes, header comment)
- Modify: `backend/tests/integration/test_tenant_isolation.py` (two checks + two `ISOLATION_CHECKS` entries)
- Test: `backend/tests/integration/test_booking_state.py` (HTTP tests)
- Modify (BOILERPLATE, regenerated): `frontend/openapi.json`, `frontend/src/api/schema.d.ts`

**Interfaces:**
- Consumes: `cancel_booking`, `complete_booking`, `BookingStateChanged` from Task 1.

- [ ] **Step 1: Write the failing tests**
  - `test_owner_cancels_over_http` — POST `/api/v1/bookings/{id}/cancel` → 200, `json()["state"] == "cancelled"`.
  - `test_staff_completes_over_http` — invited Staff POST `/complete` → 200, `"completed"`.
  - `test_second_cancel_gives_409_with_message` — second POST → 409, `json()["error"]["code"] == "booking_state_changed"`, message contains `"cancelled"` (check the envelope keys against `ErrorEnvelope` in `core/errors.py`).
  - `test_technician_only_gets_403` — `set_owner_roles(business_id, ["technician"])` (as in `test_phone_booking.py`); POST cancel on a real id AND on `uuid.uuid7()` → both 403.
  - `check_cancel_booking` / `check_complete_booking` in the isolation file — A posts on B's Booking → `assert_not_found`; B's Booking state is still `"confirmed"`.
- [ ] **Step 2: Run** `uv run pytest tests/integration/test_booking_state.py tests/integration/test_tenant_isolation.py -v` → FAIL (404 route missing; registry test lists the new routes only after Step 3).
- [ ] **Step 3: Implement** the two routes in `router.py`, same style as `list_free_slots`; register in `ISOLATION_CHECKS` as `("POST", "/api/v1/bookings/{booking_id}/cancel")` and `("POST", "/api/v1/bookings/{booking_id}/complete")`.
- [ ] **Step 4: Run** the full backend suite `uv run pytest -q` → PASS. Run `uv run python -m app.export_openapi ../frontend/openapi.json`, then in PowerShell `cd frontend; npm run gen:api; npm run typecheck` → PASS.
- [ ] **Step 5: Commit** `feat(bookings): cancel and complete routes (story 5.3)` and `chore(api): regenerate OpenAPI for story 5.3`.

### Task 4: finish

- [ ] Set `5-3-cancel-and-complete-bookings: done` in `_bmad-output/implementation-artifacts/sprint-status.yaml` on this branch.
- [ ] One whole-branch review by an Opus subagent; fix findings with regression tests.
- [ ] Open the PR (closes the story's GitHub issue). Then `docs/agents/after-story.md`.
