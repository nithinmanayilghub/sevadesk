# Story 5.5: Deleting a Customer also deletes their Bookings — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The confirm dialog shows how many Bookings a Customer delete removes (UX-DR28), and one test proves no row of that Customer remains in any table.

**Architecture:** The delete itself is already on main (refactor PR #76): `inbox.delete_customer` (`inbox/service.py:330-370`) calls `bookings_service.delete_for_customer` (`bookings/service.py:285-304`), which checks the Role, takes the capacity lock, deletes the Bookings, then lets inbox delete its own rows, all in one transaction. The lock-order test (AR-23) exists (`test_delete_customer_bookings.py:79`). Missing: (a) a `booking_count` on `CustomerOut`, owned by the bookings module because it owns the table, and (b) one test that checks all five Customer tables for a Customer who has Bookings.

**Tech Stack:** FastAPI + SQLAlchemy (backend), Next.js + vitest + openapi-typescript (frontend).

**Spec:** `_bmad-output/planning-artifacts/epics.md` — Story 5.5 (line 1006) and UX-DR28 (line 163).

## Global Constraints

- UX-DR28: "Delete Customer confirm dialog names what is deleted (Conversations, Bookings) and says it cannot be undone."
- Module rule: inbox never reads the `bookings` table; it calls `bookings_service`.
- Tenant filter (AD-3): every count starts from the repository's `_select()`.
- Role check first (FR-10): `customer_details` checks `MANAGE_CUSTOMER_DATA` before any read.
- Tables that hold Customer data today: customers, visitor_tokens, conversations, messages, bookings.
- Backend tests run in WSL; frontend tests run in Windows PowerShell. Not both at once.
- After the schema change: `uv run python -m app.export_openapi ../frontend/openapi.json`, then `npm run gen:api` (CI checks both files are fresh).
- Backend checks CI runs: `pytest`, `pytest -m isolation`, `ruff check`, `ruff format --check`, `lint-imports`.

## Review Focus

1. Bookings in every state are deleted, so all states count. Test: a cancelled Booking still counts.
2. Another Customer's Bookings must not count. Test: a phone-in Booking of another Customer is not counted.
3. A Customer with 0 Bookings: the dialog still reads well ("0 bookings"). Frontend test.
4. One Booking reads singular ("1 booking"). Frontend test.
5. A phone-in Customer (name + phone, no Conversation) can also be deleted, and their rows go. Backend test (the UI has no path to it yet: log in `gaps.md`, out of scope).

Staff calling `/customer` get 403 before any count: already tested (`test_inbox_delete_customer.py:202-216`), no new test.

---

### Task 1: Count the Bookings, and prove no row remains (backend) — CORE

**Files:**
- Modify: `backend/app/modules/bookings/repository.py` (add `count_for_customer`)
- Modify: `backend/app/modules/bookings/service.py` (add `count_for_customer`)
- Modify: `backend/app/modules/inbox/schemas.py:201-208` (add `booking_count`)
- Modify: `backend/app/modules/inbox/service.py:313-326` (fill it)
- Generated: `frontend/openapi.json`, `frontend/src/api/schema.d.ts`
- Test: `backend/tests/integration/test_delete_customer_bookings.py`

**Interfaces:**
- Produces: `BookingRepository.count_for_customer(customer_id: uuid.UUID) -> int`
- Produces: `bookings_service.count_for_customer(session: Session, customer_id: uuid.UUID) -> int`. No actor: a read for another module, like `business_service.inbox_facts`. Docstring says "the caller has already checked MANAGE_CUSTOMER_DATA". No capacity lock: it only reads.
- Produces: `CustomerOut.booking_count: int`

- [ ] **Step 1: Change the helper.** `_chat_with_booking` returns `(customer_id, conversation_id, booking_id)`; `booking_id = response.json()["booking_id"]`. Update its callers.
- [ ] **Step 2: Write the failing tests.** Import `details`, `ids_of`, `rows_left`, `NONE_LEFT` from `test_inbox_delete_customer`.
  - `test_details_count_the_customers_bookings`: chat Customer with one Booking; another Customer books by phone (`PHONE_URL`, `phone_body(service_id, start=MON_10.replace(hour=11))`) → `details(business_id, conversation_id).booking_count == 1`.
  - `test_details_count_cancelled_bookings_too`: `owner.post(f"/api/v1/bookings/{booking_id}/cancel")` → 200; then `booking_count == 1`.
  - `test_delete_leaves_no_row_in_any_table` (replaces the checks in `test_delete_removes_the_customers_bookings`): read `ids_of(conversation_id)` before the delete; after the 204, `rows_left(...) == NONE_LEFT` and the Booking count is 0.
  - `test_delete_a_phone_in_customer`: phone-in Booking → read its `customer_id` from the Booking row → DELETE → 204; 0 Booking rows and 0 Customer rows for that id.
  - In the lock-order test, also assert `_first(statements, "DELETE FROM bookings") < _first(statements, "DELETE FROM customers")`.
- [ ] **Step 3: Run and see the count tests fail** — `MSYS_NO_PATHCONV=1 wsl --cd ".../backend" -- bash -lc "uv run pytest tests/integration/test_delete_customer_bookings.py"` → the two count tests FAIL (`booking_count` missing). The others may already pass: they pin existing behaviour.
- [ ] **Step 4: Implement.** Repository, copying `inbox/repository.py:183`: `self.session.scalar(self._select().where(Booking.customer_id == customer_id).with_only_columns(func.count(), maintain_column_froms=True))`. Service: a thin wrapper. `customer_details`: `booking_count=bookings_service.count_for_customer(session, customer.id)`.
- [ ] **Step 5: Run** both delete test files → PASS. Then the CI backend checks (Global Constraints).
- [ ] **Step 6: Regenerate** the API files.
- [ ] **Step 7: Commit** `feat(inbox): Customer details count their Bookings (story 5.5)`.
- [ ] **Checkpoint:** stop for the user (CORE task).

### Task 2: The confirm dialog lists Bookings (frontend) — STANDARD

**Files:**
- Modify: `frontend/src/components/CustomerSheet.tsx`
- Test: `frontend/src/components/CustomerSheet.test.tsx`

**Interfaces:**
- Consumes: `booking_count: number` on the `/customer` response.

Scope note: the sheet also gets a "Bookings" row next to Conversations and Messages. The ACs only ask for the dialog, but the Owner should see the same numbers before pressing Delete. It is one `<dt>/<dd>` pair.

- [ ] **Step 1: Write the failing tests.** Add `booking_count: 2` to `CUSTOMER` by hand (the mock is cast `as never`, so TypeScript will not ask for it). Expect exactly:
  `"This deletes their 1 conversation, 3 messages and 2 bookings. This cannot be undone."`
  Add `test("one booking reads singular")` (1 → "and 1 booking.") and `test("no bookings still reads well")` (0 → "and 0 bookings."). The counts test also sees `2` in a "Bookings" row.
- [ ] **Step 2: Run** `npx vitest run src/components/CustomerSheet.test.tsx` in PowerShell → FAIL.
- [ ] **Step 3: Implement.** Add the row. Dialog text: `This deletes their {conversations}, {messages} and {bookings}. This cannot be undone.` with the existing `count()` helper. Remove the stale "No Bookings yet" header comment.
- [ ] **Step 4: Run** the test file, `npx tsc --noEmit`, `npm run lint` → PASS.
- [ ] **Step 5: Commit** `feat(inbox): the delete dialog lists Bookings (story 5.5)`.

### Task 3: Close the story and Epic 5

- [ ] **Traces (DoD):** locally delete a Customer with a Booking. In Grafana Cloud, find the DELETE trace with `customer.deleted` and its counts. Check: no name, phone, or message text in it.
- [ ] **Sprint status** (`_bmad-output/implementation-artifacts/sprint-status.yaml`, on the story branch): `5-5-...: done` and `epic-5: done`.
- [ ] **Opus whole-branch review**, then fix what it finds.
- [ ] **After-story steps** (`docs/agents/after-story.md`): `docs/learning/5-5.md`, glossary terms, `gaps.md` (phone-in Customer has no delete UI). Epic end: `architecture-map.md` gets §11 for all of Epic 5 (Stories 5.1–5.5), and the user writes a 5-sentence system recap.
- [ ] **PR** body says `Closes #26`.
