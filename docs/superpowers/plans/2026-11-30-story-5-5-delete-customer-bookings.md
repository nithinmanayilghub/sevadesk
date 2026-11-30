# Story 5.5: Deleting a Customer also deletes their Bookings — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Customer sheet and its delete confirm dialog show how many Bookings will be deleted (UX-DR28).

**Architecture:** The delete itself is already on main (refactor PR #76): `inbox.delete_customer` calls `bookings_service.delete_for_customer`, which takes the capacity lock, deletes the Bookings, then lets inbox delete its own rows, in one transaction. Tests for the lock order (AR-23) and "no row remains" exist in `backend/tests/integration/test_delete_customer_bookings.py`. This story adds only the missing piece: a `booking_count` on `CustomerOut`. The bookings module owns the Bookings table, so it owns the count; inbox asks bookings for it, the same way it already calls `delete_for_customer`.

**Tech Stack:** FastAPI + SQLAlchemy (backend), Next.js + vitest + openapi-typescript (frontend).

**Spec:** `_bmad-output/planning-artifacts/epics.md` — Story 5.5 (line 1006) and UX-DR28 (line 163).

## Global Constraints

- UX-DR28: "Delete Customer confirm dialog names what is deleted (Conversations, Bookings) and says it cannot be undone."
- Module rule: inbox never reads the `bookings` table directly; it calls `bookings_service`.
- Tenant filter (AD-3): every count starts from the repository's `_select()`.
- Role check first (FR-10): `customer_details` already checks `MANAGE_CUSTOMER_DATA` before any read.
- Backend tests run in WSL; frontend tests run in Windows PowerShell. Not both at once.
- After the schema change: `uv run python -m app.export_openapi ../frontend/openapi.json` then `npm run gen:api` (CI checks both files are fresh).

## Review Focus

1. Bookings in every state (pending, confirmed, cancelled, completed) are deleted, so all of them count. Test: count includes a cancelled Booking.
2. Another Business's or another Customer's Bookings must not count. Test: another Customer's Booking is not counted.
3. A Customer with 0 Bookings: the dialog still reads well ("0 bookings"). Test in the frontend.
4. One Booking: singular "1 booking". Test in the frontend.
5. Staff calling `/customer` still get 403 before any count runs — already covered by the existing Role-first code path; no new test.

---

### Task 1: `booking_count` on the Customer details (backend)

**Files:**
- Modify: `backend/app/modules/bookings/repository.py` (add `count_for_customer`)
- Modify: `backend/app/modules/bookings/service.py` (add `count_for_customer`)
- Modify: `backend/app/modules/inbox/schemas.py:201-208` (add field)
- Modify: `backend/app/modules/inbox/service.py:313-326` (fill field)
- Modify: `frontend/openapi.json`, `frontend/src/api/schema.d.ts` (generated)
- Test: `backend/tests/integration/test_delete_customer_bookings.py`

**Interfaces:**
- Produces: `BookingRepository.count_for_customer(customer_id: uuid.UUID) -> int`
- Produces: `bookings_service.count_for_customer(session: Session, customer_id: uuid.UUID) -> int` — no Role check inside; the caller (`customer_details`) already checked `MANAGE_CUSTOMER_DATA`.
- Produces: `CustomerOut.booking_count: int`

- [ ] **Step 1: Write the failing tests** in `test_delete_customer_bookings.py`, reusing `_chat_with_booking`, `make_shop`, and the `details` helper pattern from `test_inbox_delete_customer.py`:
  - `test_details_count_the_customers_bookings`: one chat Customer with one Booking, another Customer with one Booking → `details(...).booking_count == 1`.
  - `test_details_count_cancelled_bookings_too`: cancel the Booking by its route, then → `booking_count == 1` (it will still be deleted).
- [ ] **Step 2: Run and see them fail** — `wsl --cd ... -- bash -lc "uv run pytest tests/integration/test_delete_customer_bookings.py -k details"` → FAIL (`booking_count` missing).
- [ ] **Step 3: Implement.** Repository: `select(func.count())` from `_select().where(Booking.customer_id == customer_id)` (all states). Service: a thin wrapper. `customer_details`: `booking_count=bookings_service.count_for_customer(session, customer.id)`.
- [ ] **Step 4: Run the bookings + inbox delete test files** → PASS. Then `ruff check` and `ruff format --check`.
- [ ] **Step 5: Regenerate the API files** (commands in Global Constraints).
- [ ] **Step 6: Commit** `feat(inbox): Customer details count their Bookings (story 5.5)`.

### Task 2: The confirm dialog lists Bookings (frontend)

**Files:**
- Modify: `frontend/src/components/CustomerSheet.tsx`
- Test: `frontend/src/components/CustomerSheet.test.tsx`

**Interfaces:**
- Consumes: `booking_count: number` on the `/customer` response.

- [ ] **Step 1: Write the failing tests.** Add `booking_count: 2` to `CUSTOMER`. Change the confirm-text test to expect exactly:
  `"This deletes their 1 conversation, 3 messages and 2 bookings. This cannot be undone."`
  Add `test("one booking reads singular")` (booking_count 1 → "and 1 booking.") and `test("no bookings still reads well")` (0 → "and 0 bookings."). Add to the counts test: the sheet shows a "Bookings" row with `2`.
- [ ] **Step 2: Run** `npx vitest run src/components/CustomerSheet.test.tsx` in PowerShell → FAIL.
- [ ] **Step 3: Implement.** Add a `Bookings` `<dt>/<dd>` row. Dialog text: `This deletes their {conversations}, {messages} and {bookings}. This cannot be undone.` using the existing `count()` helper. Remove the stale "No Bookings yet" header comment.
- [ ] **Step 4: Run** the test file, then `npx tsc --noEmit` and `npm run lint` → PASS.
- [ ] **Step 5: Commit** `feat(inbox): the delete dialog lists Bookings (story 5.5)`.

### Task 3: Close the story

- [ ] Set `5-5-deleting-a-customer-also-deletes-their-bookings: done` in `_bmad-output/implementation-artifacts/sprint-status.yaml` (on the story branch).
- [ ] Opus whole-branch review, then `docs/agents/after-story.md` steps. 5.5 ends Epic 5: notes update `architecture-map.md` and ask for a 5-sentence system recap.
- [ ] PR body says `Closes #26`.
