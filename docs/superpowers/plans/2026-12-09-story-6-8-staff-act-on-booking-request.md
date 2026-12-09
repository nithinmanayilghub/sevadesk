# Story 6.8: Staff confirm, change, or decline a Booking Request — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An Owner or Staff member sees an open Booking Request as a card in the Conversation (and a "Booking Request" badge in the Inbox list) and can Confirm, Change, or Decline it in one tap; the Customer sees the result on the Chat Page within 5 s.

**Architecture:** `bookings` owns the three new state changes (`confirm_request`, `change_request`, `decline_request`). Each one goes through `_capacity_writer` (Role check, then the capacity lock) and ONE guarded `UPDATE … WHERE state = 'requested' AND expires_at > now`. `inbox` owns the routes (they need Customer names and Messages) and, after bookings returns, locks the chat row and saves ONE `system` Message with the UX copy. The Chat Page already shows system Messages and already polls, so it needs no change. The card's data comes from a new read `bookings.open_request_for_chat`; the Inbox badge from `bookings.chats_with_open_request`. Both are derived on read (AD-10), never stored.

**Tech Stack:** FastAPI, SQLAlchemy 2, Postgres, pytest (backend tests in WSL); Next.js, openapi-typescript, vitest (frontend tests in Windows PowerShell).

**Spec:** `_bmad-output/planning-artifacts/epics.md` Story 6.8 (line ~1328); `_bmad-output/planning-artifacts/ux-designs/ux-seva-desk-2026-11-01/EXPERIENCE.md` (Voice table, "Booking Request card", "Inbox row"); `ARCHITECTURE-SPINE.md` AD-7, AD-9, AD-10, AD-15. GitHub issue #34.

## Global Constraints

- Copy, exact (EXPERIENCE.md Voice table):
  - Confirm and Change: `Confirmed: {Service}, {date}, {time}.` → e.g. `Confirmed: Fan repair, Mon, 30 Nov, 10:00 am.`
  - Decline: `{Business} can't take this request. Reason: {reason}.`
  - Dates `Mon, 30 Nov`; times `10:00 am` (12-hour, lower-case am/pm); always the Business timezone.
- Every capacity write starts at `_capacity_writer` (Role check, THEN lock). The code guard `tests/unit/test_capacity_writer_guard.py` must stay green.
- Lock order (AD-15): capacity lock first, the Conversation row second. The inbox Message is written AFTER `bookings` returns (the capacity lock is still held until commit).
- Every state change is a guarded `UPDATE`; "expired" is worked out on read (`status_of`). A request past `expires_at` can never be confirmed, changed or declined.
- Who may act: `Permission.USE_INBOX_AND_BOOKINGS` (Owner, Staff). A Technician-only User gets 403 and learns nothing.
- With exactly one active Technician, nobody picks: `_choose_technician` assigns them (UX-DR29).
- No name, phone, address or reason text in any log or trace event (AD-13).
- No commit in services; the route owns the transaction (AD-15).
- Backend tests: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest <path> -q`. Frontend: PowerShell, `cd frontend; npx vitest run <path>`.
- API types: `uv run python -m app.export_openapi ../frontend/openapi.json` (WSL, in backend), then PowerShell `cd frontend; npm run gen:api; npm run typecheck`.

## Review Focus

1. **An old request that the sweep has not marked yet** (past `expires_at`, still `requested` in the table). Expect: Confirm/Change/Decline give 409 "This Booking is expired now…", and nothing changes. Pinned by `test_expired_request_cannot_be_confirmed_or_declined` (Task 1).
2. **Two Users tap Confirm (or Confirm + Decline) at once.** Expect: one wins; the other gets 409 with the server's clear message; ONE system Message. Pinned by `test_two_users_act_at_once_one_wins` (Task 4).
3. **The Agent still owes a reply when Staff confirm.** The system Message is a Business-side Message, so `reply_pending` becomes false and the Agent's late reply is dropped. KNOWN LIMIT, accepted on purpose: a question typed just before the decision gets no Agent answer; the Customer sees the decision, and Staff see the question in the thread. Recorded in the Task 8 epics note. Pinned by `test_decision_ends_a_pending_reply` (Task 4).
6. **The AI must never see a Slot time, not even in history** (`agent/context.py` `_turn_text`, Story 6.6 rule). The Confirmed line holds a time. Expect: the AI sees "(The team confirmed the booking.)" instead, and a follow-up "when?" gets no time and no guardrail Handoff. Pinned by `test_decision_lines_hide_the_time_from_the_ai` (Task 5).
7. **A request whose Service was turned off, or a shop with 0 active Technicians.** Expect: Change on a turned-off Service gives 409 "This Service is turned off. Confirm or decline instead."; Confirm with 0 Technicians gives 422 "No active Technician. Add one in Team settings first." Pinned in Task 2 / Task 1.
8. **An open card past its expiry** (expiry bumps no version, so the poll never says so). Expect: the pill reads "Expired" and the buttons hide. Pinned by `expiresIn` tests (Task 6) and `hides actions when expired` (Task 7).

Known limit (not fixed, on purpose): Change counts the request's own hold, the same as the Slot list (AD-9: a time is bookable exactly when the list shows it). In a one-Technician shop, a time that overlaps the request's own time cannot be picked.
4. **A bad decline reason** (only spaces, over 200 characters, control characters). Expect: 422 with the message under the `reason` field, nothing changes. Pinned by `test_decline_reason_rules` (Task 4).
5. **The chat was deleted (DPDP) or the request was handled in another tab while the card is open.** Expect: the action gives 404/409; the card shows the server message and loads again (it then disappears). Pinned by `shows the server message and reloads on 409` (Task 7).

---

## Learning tags (Story Map input)

| File | Tag | Why |
|---|---|---|
| `backend/app/modules/bookings/status.py` | CORE | the rules table gets 3 new moves |
| `backend/app/modules/bookings/service.py` | CORE | confirm / change / decline under the capacity lock |
| `backend/app/modules/bookings/repository.py` | CORE | the guarded UPDATE for requests |
| `backend/app/modules/inbox/service.py` | CORE | decide + tell the Customer, lock order |
| `backend/app/modules/agent/context.py` | CORE | the AI never sees a decision's time |
| `backend/app/modules/bookings/slots.py` | STANDARD | `slot_text` for the Confirmed line |
| `backend/app/modules/bookings/schemas.py`, `inbox/schemas.py` | STANDARD | new shapes and body rules |
| `backend/app/modules/inbox/router.py` | STANDARD | 4 routes |
| `frontend/src/components/BookingRequestCard.tsx` (new) | STANDARD | the card and its 3 actions |
| `frontend/src/components/ConversationView.tsx`, `InboxList.tsx`, `StatusBadge.tsx` | STANDARD | wiring and the badge |
| `frontend/src/lib/time.ts` | STANDARD | `expiresIn` |
| `frontend/openapi.json`, `frontend/src/api/schema.d.ts` | BOILERPLATE | generated |

---

### Task 1: bookings — Confirm a request (CORE)

**Files:**
- Modify: `backend/app/modules/bookings/status.py` (`BookingAction`, `MOVES`)
- Modify: `backend/app/modules/bookings/repository.py` (new `settle_request`)
- Modify: `backend/app/modules/bookings/service.py` (new `confirm_request`, `_open_request`; header comment)
- Test: `backend/tests/integration/test_request_decisions.py` (new); `backend/tests/unit/test_booking_status_rules.py` (line ~22: the live-request row now expects `("confirm", "change", "decline")`, not `()`; update its comment)

**Interfaces:**
- Produces:
  - `_choose_technician`: with 0 active Technicians it raises `_technician_error("No active Technician. Add one in Team settings first.")` (was "cannot get here": a request made earlier can meet a team with nobody active now).
  - `BookingAction = Literal["cancel", "complete", "confirm", "change", "decline"]`; `MOVES["confirm"] = Move("requested", "confirmed", USE_INBOX_AND_BOOKINGS)`, `MOVES["change"] = Move("requested", "confirmed", …)`, `MOVES["decline"] = Move("requested", "declined", …)`. So `status_of` gives a live request the actions `("confirm", "change", "decline")` for Owner/Staff.
  - `BookingRepository.settle_request(booking_id: UUID, now: datetime, values: dict[str, object]) -> bool` — `update_where(values, Booking.id == booking_id, Booking.state == "requested", Booking.expires_at > now) == 1`.
  - `bookings_service.confirm_request(session, actor, booking_id: UUID, technician_id: UUID | None) -> BookingOut`.
  - Private `_open_request(bookings: BookingRepository, booking_id: UUID, now: datetime) -> Booking`: missing → `NotFound`; effective state (via `status_of(row, now, ())`) not `requested` → `BookingStateChanged(state)`.

- [ ] **Step 1: Write the failing tests.** Test setup: import `shop`, `ready_chat`, `request` from `tests/integration/test_booking_requests.py`. Give `ready_chat` an optional `token: str | None = None` and pass it to `new_chat(..., token=token)`, so Task 4 can poll as that visitor. Tests that need a second member use `make_shop(sign_up_owner)` directly (it returns the owner client that `invite_member(owner, ["technician"])` needs). Helper `confirm(business_id, booking_id, technician_id=None, actor=None)` runs `bookings_service.confirm_request` in its own `Session` + `session.begin()` + `tenant_scope`, with `owner_actor(business_id)` by default.
  - Before each test, say in one line what it checks (CLAUDE.md §3).
  - `test_confirm_with_one_technician_assigns_them`: request at `MON_10`, confirm with `technician_id=None` → `out.state == "confirmed"`, `out.technician_membership_id == membership_of(business_id)`, the row's state is `confirmed`.
  - `test_confirm_needs_a_pick_with_two_technicians`: invite a second member with roles `["technician"]` (`invite_member` fixture); confirm with `None` → `AppError` with `status_code == 422` and field `technician_membership_id`; the row is still `requested`.
  - `test_confirm_refuses_a_busy_technician`: two Technicians; `book(... state="confirmed", technician_id=second)` at `MON_10`; request at `MON_10` (the shop still has room: 2 Technicians); confirm with `second` → `TechnicianBusy`.
  - `test_expired_request_cannot_be_confirmed_or_declined` (Review Focus 1): request, then `move_clock(monkeypatch, NOW + timedelta(hours=12))`; confirm → `BookingStateChanged` whose message contains `"expired"`; row state still `requested` in the table. (Decline half is added in Task 2.)
  - `test_confirm_twice_is_refused`: confirm, then confirm again → `BookingStateChanged` with `"confirmed"`.
  - `test_technician_only_user_cannot_confirm`: invite `["technician"]`; confirm as `member_actor(...)` → `Forbidden` (`accounts/permissions.py`).
  - `test_confirm_with_no_active_technician`: deactivate the only Technician (SQL on `memberships`, as `membership_is_active` tests do); confirm → 422 on `technician_membership_id` with "No active Technician. Add one in Team settings first."
  - `test_other_business_request_is_not_found`: request in Business A, confirm inside Business B's `tenant_scope` with B's owner → `NotFound`.
  - `test_live_request_offers_confirm_change_decline`: `status_of(row, NOW, permissions_for({"owner"})).actions == ("confirm", "change", "decline")`.
- [ ] **Step 2: Run** `uv run pytest tests/integration/test_request_decisions.py -q` → FAIL (`confirm_request` not defined).
- [ ] **Step 3: Implement** the Interfaces above. `confirm_request` steps: `move = MOVES["confirm"]`; `bookings = _capacity_writer(session, actor, move.permission)`; `now = business_clock(session).now`; `row = _open_request(bookings, booking_id, now)`; `technician_id = _choose_technician(session, technician_id)`; `if bookings.technician_busy(technician_id, row.starts_at, row.ends_at): raise TechnicianBusy()`; `if not bookings.settle_request(booking_id, now, {"state": move.to_state, "technician_membership_id": technician_id}): raise BookingStateChanged(...)` (defensive: the lock makes this rare); re-read the row (`get_or_raise`, then `session.refresh`), `_record_write(session, row, "booking.state_changed", {"from": "requested", "to": "confirmed"})`, `return _to_out(row, now, actor)`. Update the `BookingStateChanged` docstring ("no longer in the state it was"), and the module header comment (Story 6.8 functions). Keep the `MOVES` comment true: `_move_state` serves cancel/complete; confirm/change/decline read `MOVES` for their permission and states.
- [ ] **Step 4: Run** the test file and `tests/unit/test_capacity_writer_guard.py`, `tests/unit/test_booking_status_rules.py`, `tests/integration/test_booking_status.py` → PASS.
- [ ] **Step 5: Commit** `feat(bookings): confirm a Booking Request (story 6.8)`.
- [ ] **Checkpoint (CORE):** stop, show the user the guarded UPDATE and the step order, wait.

### Task 2: bookings — Change and Decline (CORE)

**Files:**
- Modify: `backend/app/modules/bookings/service.py` (`change_request`, `decline_request`)
- Modify: `backend/app/modules/bookings/schemas.py` (`RequestChange`)
- Modify: `backend/app/modules/bookings/slots.py` (`slot_text`)
- Modify: `backend/app/modules/agent/flow.py` (import `_WEEKDAYS`/`_MONTHS` from `slots.py` instead of its own copy)
- Test: `backend/tests/integration/test_request_decisions.py`, `backend/tests/unit/test_slots.py`

**Interfaces:**
- Consumes: `_open_request`, `settle_request`, `MOVES` (Task 1).
- Produces:
  - `class RequestChange(BaseModel)`: `starts_at: AwareDatetime`, `technician_membership_id: uuid.UUID | None = None`. Reuse `BookingChoice.time_picked` message for an empty `starts_at` (make it a shared validator, not a copy).
  - `bookings_service.change_request(session, actor, booking_id: UUID, change: RequestChange) -> BookingOut`.
  - `bookings_service.decline_request(session, actor, booking_id: UUID) -> BookingOut`.
  - `slots.slot_text(starts_at: datetime, tz: ZoneInfo) -> str` → `"Mon, 30 Nov, 10:00 am"`. The fixed English names `WEEKDAYS` / `MONTHS` MOVE from `agent/flow.py` to `slots.py` (one copy); `flow.slot_label` imports them. Never `strftime("%a")`.
  - `class ServiceTurnedOff(AppError)`: 409, code `service_turned_off`, message `"This Service is turned off. Confirm or decline instead."`.

- [ ] **Step 1: Write the failing tests.**
  - `test_change_moves_to_a_free_slot_and_confirms`: request at `MON_10`; change to `MON_10 + 2*HOUR` → `state == "confirmed"`, `starts_at == MON_10 + 2*HOUR`, `ends_at == starts_at + HOUR`, Technician assigned, `price_paise == 49900` (the quote's Price, kept); `MON_10` is free again (`free_starts` contains it).
  - `test_change_to_a_taken_slot_is_refused`: `book(... MON_10 + 2*HOUR, "confirmed")`; change to it → `SlotUnavailable`; row unchanged (`requested`, `MON_10`).
  - `test_decline_frees_the_slot`: request; decline → `state == "declined"`; `MON_10` in `free_starts`; `technician_membership_id is None`.
  - Extend `test_expired_request_cannot_be_confirmed_or_declined` with decline and change → `BookingStateChanged`.
  - `test_change_with_service_turned_off`: request; `UPDATE services SET is_active = false`; change → `ServiceTurnedOff`; confirm still works.
  - Unit: `slot_text(datetime(2026, 11, 30, 4, 30, tzinfo=UTC), ZoneInfo("Asia/Kolkata")) == "Mon, 30 Nov, 10:00 am"`; noon → `"12:00 pm"`; 00:30 local → `"12:30 am"`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** `change_request`: `_capacity_writer` with `MOVES["change"].permission`; `_open_request`; `service = business_service.get_active_service(session, row.service_id)`, turning its `NotFound` into `ServiceTurnedOff` (the row exists, so NotFound would mislead); `clock = business_clock(session)`; recount: `change.starts_at` must be in `{s.start for s in _free_slots(session, service, clock)}` else `SlotUnavailable` (the request's own hold still counts: same rule as the Slot list the sheet shows, AD-9); `starts_at = change.starts_at.astimezone(UTC)`, `ends_at = starts_at + duration`; `_choose_technician`; `technician_busy` → `TechnicianBusy`; `settle_request(… {"state": "confirmed", "starts_at": …, "ends_at": …, "technician_membership_id": …})`; `_record_write(... "booking.state_changed", {"from": "requested", "to": "confirmed", "moved": True})`. `decline_request`: same frame, `settle_request(… {"state": "declined"})`. Pull the shared frame (lock → `_open_request` → … → re-read, `_record_write`, `_to_out`) into one private helper so the three functions differ only in their checks and values.
- [ ] **Step 4: Run** the decision tests, the slots unit tests, and the guard test → PASS.
- [ ] **Step 5: Commit** `feat(bookings): change and decline a Booking Request (story 6.8)`.
- [ ] **Checkpoint (CORE):** stop, wait.

### Task 3: bookings — reads for the card and the badge (STANDARD)

**Files:**
- Modify: `backend/app/modules/bookings/service.py`, `repository.py`, `schemas.py`
- Test: `backend/tests/integration/test_request_decisions.py`

**Interfaces:**
- Produces:
  - `BookingRepository.open_request_for_chat(conversation_id: UUID, now: datetime) -> Booking | None` — `state == "requested" AND expires_at > now AND conversation_id == :id`, newest first, limit 1. The SAME filter as the badge, so card and badge always agree (a hand-made Booking after the request does not hide it).
  - `class BookingRequestOut(BaseModel)`: `booking_id`, `customer_id`, `service_id`, `service_name: str`, `price_paise: int`, `starts_at`, `ends_at`, `expires_at: datetime`, `address: str | None`, `timezone: str`, `actions: list[BookingAction]`, `technicians: list[TechnicianOut]` (active ones, for the picker).
  - `bookings_service.open_request_for_chat(session, actor, conversation_id: UUID) -> BookingRequestOut | None` — Role check `USE_INBOX_AND_BOOKINGS` first; then the repository read above. Read only: no lock. (inbox checks the chat exists BEFORE calling it: Task 4.) `service_name` from `business_service.service_names` (it includes turned-off Services).
  - `BookingRepository.chats_with_open_request(conversation_ids: Collection[UUID], now: datetime) -> set[UUID]` — one query: `state == "requested"`, `expires_at > now`, `conversation_id IN ids`.
  - `bookings_service.chats_with_open_request(session, conversation_ids) -> set[UUID]` — no Role check (inbox's `list_inbox` checked it), empty input → empty set without a query.

- [ ] **Step 1: Write the failing tests.** `test_card_shows_the_open_request` (all fields; `actions == ["confirm", "change", "decline"]`; `address == ADDRESS`; `service_name == "Fan repair"`); `test_card_is_none_without_open_request` (no booking; after decline; after expiry); `test_card_survives_a_later_manual_booking` (request, then `book(... MON_10 + 3*HOUR, "confirmed")` on the same chat → card still shows the request); `test_badge_ids` (two chats, one with an open request → only that id; an expired one is not in the set).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(bookings): reads for the Booking Request card and badge (story 6.8)`.

### Task 4: inbox — decide, tell the Customer, routes, badge (CORE)

**Files:**
- Modify: `backend/app/modules/inbox/service.py` (new section "Booking Requests (story 6.8)"; `_row` / `list_inbox`)
- Modify: `backend/app/modules/inbox/schemas.py` (`InboxRow.booking_request`, `RequestConfirmIn`, `RequestChangeIn`, `RequestDeclineIn`, `BookingRequestCard`)
- Modify: `backend/app/modules/inbox/router.py` (4 routes)
- Modify (generated): `frontend/openapi.json`, `frontend/src/api/schema.d.ts`
- Test: `backend/tests/integration/test_request_decisions_api.py` (new); `backend/tests/integration/test_inbox_list.py` (badge)

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces (HTTP; all `responses={401, 403, 404, 409, 422}` with `_ERROR`):
  - `GET /api/v1/inbox/conversations/{conversation_id}/booking-request` → `BookingRequestCard | None`, `operation_id="get_booking_request"`. `BookingRequestCard` = every `BookingRequestOut` field + `customer_name: str | None` (`conversation.name or customer.name`: Story 6.4 saves the chat's name on the Conversation), `customer_phone: str | None` (from the Customer), `problem: str | None` (`conversation.problem`; Story 6.4 notes promise the team sees it). `booking_request_card` does the Role check, then `ConversationRepository(session).get_or_raise(conversation_id)` (another Business's chat → 404), then calls bookings.
  - `POST /api/v1/inbox/booking-requests/{booking_id}/confirm`, body `RequestConfirmIn {technician_membership_id: UUID | None = None}` → `BookingOut`, `operation_id="confirm_booking_request"`.
  - `POST /api/v1/inbox/booking-requests/{booking_id}/change`, body `RequestChangeIn(RequestChange)` → `BookingOut`, `operation_id="change_booking_request"`.
  - `POST /api/v1/inbox/booking-requests/{booking_id}/decline`, body `RequestDeclineIn {reason: str}` → `BookingOut`, `operation_id="decline_booking_request"`.
  - `InboxRow.booking_request: bool`.
  - `RequestDeclineIn.reason`: stripped; 1–200 characters; no control characters (reuse `_has_refused_characters` with no allowed controls). Messages: empty → `"Pick or type a reason."`; too long → `"Keep the reason under 200 characters."`; bad characters → `"Remove the special characters."`. Use the same `PydanticCustomError` style as the other inbox bodies.
  - inbox service: `confirm_request(session, actor, booking_id, data) -> BookingOut`, `change_request(...)`, `decline_request(...)`, `booking_request_card(session, actor, conversation_id) -> BookingRequestCard | None`.
  - Private `_tell_customer(session, conversation_id: UUID, body: str) -> None`: `ConversationRepository(session).lock(conversation_id)` (None → `NotFound`), then `_append(…, Message(author_type="system", body=body, lang="en"))`. The Conversation state does NOT change.
  - Copy built in inbox: confirm/change → `f"Confirmed: {service_name}, {slot_text(out.starts_at, clock.tz)}."` (service name from `business_service.service_names`); decline → `f"{business_service.business_name(session)} can't take this request. Reason: {reason}."`, where ONE trailing `.` of the reason is dropped first (no "Reason: X..").
  - Exported constants in `inbox/service.py`, used by the copy AND by Task 5: `CONFIRMED_PREFIX = "Confirmed: "`, `DECLINED_MARKER = " can't take this request. Reason: "`.

- [ ] **Step 1: Write the failing tests** (HTTP, through the owner client from `make_shop`; make the request with the Task 1 helpers).
  - `test_confirm_tells_the_customer`: make the chat with `ready_chat(..., token=tok)`; POST confirm → 200, `state == "confirmed"`; the Customer's poll (`GET /api/v1/chat/{slug}/messages` with the visitor cookie `tok`, as in `test_chat_poll.py`) shows a last Message `author_type == "system"`, body `"Confirmed: Fan repair, Mon, 30 Nov, 10:00 am."`; snapshot `booking_state == "confirmed"`; conversation state unchanged.
  - `test_change_tells_the_new_time`: body `{"starts_at": "2026-11-30T12:00:00+05:30"}` → Message `"Confirmed: Fan repair, Mon, 30 Nov, 12:00 pm."`.
  - `test_decline_tells_the_reason`: body `{"reason": "  No technician free.  "}` → Message `"{business name} can't take this request. Reason: No technician free."` (one period only; read the name the way `sign_up_owner` sets it).
  - `test_decline_reason_rules` (Review Focus 4): `"   "`, `"x" * 201`, `"a\x00b"` → 422, field `reason`; booking still `requested`; no new Message.
  - `test_two_users_act_at_once_one_wins` (Review Focus 2): like `test_two_requests_for_last_slot_one_wins` — open a Session that runs `inbox_service.confirm_request` and holds it uncommitted; a thread runs `inbox_service.decline_request`; the thread waits (`is_alive()` after 1 s); after commit the thread got `BookingStateChanged` whose message says `"confirmed"`; exactly ONE system Message.
  - `test_decision_ends_a_pending_reply` (Review Focus 3, the accepted limit): the Customer sends one Message (reply pending), Staff confirm → `poll_for_member` snapshot says `reply_pending == False`.
  - `test_card_route`: 200 with the card (customer name/phone/problem `None` for a fresh chat; after saving a name on the Conversation, `customer_name` is that name); after decline → 200 with `null`; as a Technician-only member → 403; another Business's chat → 404.
  - `test_inbox_row_badge` (in `test_inbox_list.py`): the row of a chat with an open request has `booking_request: true`; others `false`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** Each inbox decision: call bookings FIRST (Role check + capacity lock + guarded UPDATE), THEN `_tell_customer` (the chat row lock comes second: AD-15). A comment on each says so. `list_inbox`: one call `bookings_service.chats_with_open_request(session, {c.id for c, _ in shown})`, then `_row(conversation, newest, booking_request=…)`. Routes call the service only. Regenerate the API types (Global Constraints).
- [ ] **Step 4: Run** the new file, `test_inbox_list.py`, `test_chat_poll.py`, `test_booking_requests.py`, then PowerShell `cd frontend; npm run typecheck` → PASS.
- [ ] **Step 5: Commit** `feat(inbox): confirm, change, decline routes tell the Customer (story 6.8)` and `chore(api): regenerate OpenAPI for story 6.8`.
- [ ] **Checkpoint (CORE):** stop, show the lock order and the copy, wait.

### Task 5: agent — the AI never sees a decision's time (CORE)

**Files:**
- Modify: `backend/app/modules/agent/context.py` (`_turn_text`)
- Test: `backend/tests/unit/test_agent_context.py`; `backend/tests/integration/test_agent_slots.py` (or the closest agent-flow integration file)

**Interfaces:**
- Consumes: `inbox_service.CONFIRMED_PREFIX`, `inbox_service.DECLINED_MARKER` (Task 4).
- Produces: in `_turn_text`, a `system` Message whose body starts with `CONFIRMED_PREFIX` becomes `"(The team confirmed the booking.)"`; one that contains `DECLINED_MARKER` becomes `"(The team declined the request.)"`. Every other Message is unchanged. Same spirit as the 6.6 time-hiding already in `context.py`.

- [ ] **Step 1: Write the failing tests.** Unit: `_turn_text` of a system Message `"Confirmed: Fan repair, Mon, 30 Nov, 10:00 am."` → `"(The team confirmed the booking.)"` and contains no digit; a decline line → `"(The team declined the request.)"`; the FR-22 system line is unchanged. Integration `test_decision_lines_hide_the_time_from_the_ai`: confirm a request, the Customer sends "when is it?", the FakeAI's recorded prompt/history holds no `"10:00"`, and the chat is not handed off with `guardrail`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** `tests/unit/test_agent_context.py` and the agent integration file → PASS.
- [ ] **Step 5: Commit** `fix(agent): hide booking-decision times from the AI (story 6.8)`.
- [ ] **Checkpoint (CORE):** stop, wait.

### Task 6: frontend — Inbox badge, countdown text, Calendar sheet (STANDARD)

**Files:**
- Modify: `frontend/src/components/StatusBadge.tsx` (export `BookingRequestBadge`), `frontend/src/components/BookingStatus.tsx` (export `AMBER`), `frontend/src/components/InboxList.tsx`, `frontend/src/lib/time.ts` (`expiresIn`), `frontend/src/components/BookingDetailSheet.tsx`
- Modify: every test fixture of an `InboxRow` (add `booking_request: false`), found with `grep -rn "last_message_preview" src --include=*.test.*`
- Test: `frontend/src/components/StatusBadge.test.tsx`, `frontend/src/components/InboxList.test.tsx`, `frontend/src/lib/time.test.ts`, `frontend/src/components/BookingDetailSheet.test.tsx`

**Interfaces:**
- Produces: `BookingRequestBadge()` — same pill shape as `StatusBadge`, label `"Booking Request"`, lucide `CalendarClock` icon, colors `AMBER` from `BookingStatus.tsx` (`bg-status-requested/10 text-status-requested`). `expiresIn(expiresAtIso: string, now: Date): string` → `"Expired"` when time left ≤ 0, else `"Expires in N h"`, `N = max(1, ceil(hours left))`.
- `BookingDetailSheet`: the button row shows only when `may("cancel") || may("complete")`. A requested job's new `confirm/change/decline` actions are acted on from the Conversation card, not the Calendar (this story).

- [ ] **Step 1: Write the failing tests:** `expiresIn` 12 h left → `"Expires in 12 h"`; 11 h 10 min → `"Expires in 12 h"`; 20 min → `"Expires in 1 h"`; 0 or less → `"Expired"`. Badge renders its text. InboxList: a row with `booking_request: true` shows "Booking Request" next to its state badge; a row with `false` does not. BookingDetailSheet: a requested job with actions `["confirm","change","decline"]` shows no button row.
- [ ] **Step 2: Run** `npx vitest run src/lib/time.test.ts src/components/StatusBadge.test.tsx src/components/InboxList.test.tsx src/components/BookingDetailSheet.test.tsx` → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS, then `npm run typecheck`.
- [ ] **Step 5: Commit** `feat(inbox): Booking Request badge in the Inbox list (story 6.8)`.

### Task 7: frontend — the Booking Request card (STANDARD)

**Files:**
- Create: `frontend/src/components/BookingRequestCard.tsx`, `frontend/src/components/BookingRequestCard.test.tsx`
- Modify: `frontend/src/components/ConversationView.tsx`, `frontend/src/components/ConversationView.test.tsx`

**Interfaces:**
- Modify: `frontend/src/components/BookingSheet.tsx` (export `SELECT`)
- Consumes: the 4 routes (Task 4), `expiresIn`, `AMBER` (Task 6), `formatRupees`, `formatDate`, `localDate`, `formatClockRange`, `formatSlot`.
- Produces: `BookingRequestCard({ conversationId, bookingState }: { conversationId: string; bookingState: string | null | undefined })`. It loads `GET …/booking-request` with `useLoad`, inputs `[conversationId, bookingState]`: the poll snapshot's `booking_state` changes when a request arrives or someone else acts, so the card loads again then. `null` → renders nothing.

- [ ] **Step 1: Write the failing tests** (mock the API the way `BookingDetailSheet.test.tsx` does):
  - `shows the request`: Customer (`customer_name ?? customer_phone ?? "New visitor"`), Phone (a `tel:` link, when there is one), Service, `Price shown` (`formatRupees`), Slot (`formatDate(localDate(...))` + `formatClockRange`), Address, Problem (when there is one), `"Expires in 12 h"`, buttons Confirm, Change, Decline.
  - `hides actions when expired` (Review Focus 8): `expires_at` in the past → the pill says "Expired" and no buttons show.
  - `confirm with one technician posts no technician`: tap Confirm → POST `/confirm` with `{technician_membership_id: null}`; then the card loads again.
  - `confirm with two technicians needs a pick`: a Technician `<select>` shows; the POST carries the picked id.
  - `decline needs a reason`: tap Decline → a dialog with 3 native radio options in a `<fieldset>` with a `<legend>` "Reason" (there is no radio-group UI component; link the error with `aria-describedby`) (`"No technician free at this time"`, `"Outside our service area"`, `"We don't do this job"`) and an "Other reason" text box; Decline with nothing picked shows `"Pick or type a reason."` and posts nothing; with a preset it POSTs `{reason: "<preset>"}`.
  - `change posts the new time`: tap Change → a Sheet loads `GET /api/v1/bookings/slots?service_id=…`, pick a time (and a Technician when 2+) → POST `/change` with `{starts_at, technician_membership_id}`.
  - `shows the server message and reloads on 409` (Review Focus 5): POST answers 409 with an envelope → `role="alert"` shows its message; the card GET runs again.
  - ConversationView: with a poll snapshot `booking_state: "requested"`, the card's GET is called and the card shows above the Messages.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** Follow `BookingDetailSheet.tsx` for: the `saving` ref against double taps, `aria-disabled` (never `disabled`), 409 handling, `role="alert"` messages. Follow `BookingSheet.tsx` for the Slot and Technician `<select>`s in the Change sheet (the same `SELECT` class; a 409 there loads the Slots again). Card: `rounded-lg border bg-card p-4`, heading "Booking Request" + an `AMBER` pill with `expiresIn(expires_at, new Date())` (worked out on each render; the 5 s poll re-renders often enough for an hour-level count, so no timer). Confirm is the primary `Button` (the `button-action` style of EXPERIENCE.md); Change and Decline are `variant="outline"`. Buttons show only when `actions` lists them AND `expiresIn` is not "Expired". Put the card in `ConversationView` between the Handoff bar and the Messages, passing `thread.data?.snapshot?.booking_state`.
- [ ] **Step 4: Run** `npx vitest run src/components/BookingRequestCard.test.tsx src/components/ConversationView.test.tsx`, then `npm run typecheck; npm run lint` → PASS.
- [ ] **Step 5: Commit** `feat(inbox): Booking Request card with confirm, change, decline (story 6.8)`.

### Task 8: Finish

- [ ] **Step 1:** Full backend suite in WSL (unit; integration in two halves, as in earlier stories) → PASS. Frontend: `npx vitest run; npm run typecheck; npm run lint` → PASS.
- [ ] **Step 2:** Set `6-8-staff-confirm-change-or-decline-a-booking-request: done` in `_bmad-output/implementation-artifacts/sprint-status.yaml`. Add a "Notes for later stories (from Story 6.8)" line under Story 6.8 in `epics.md`: decisions are told to the Customer as `system` Messages (the AI sees them as neutral lines, never the time); a decision ends a pending Agent reply (accepted limit); `InboxRow.booking_request` is a bool, so 6.9's "Expired" badge will need its own field; the Calendar sheet does not act on requests yet.
- [ ] **Step 3:** Commit `docs(sprint): Story 6.8 done`. Then the whole-branch Opus review, mattpocock code-review, and the PR (closes #34).
