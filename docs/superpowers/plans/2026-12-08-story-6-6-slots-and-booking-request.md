# Story 6.6 — The Agent offers free Slots and creates a Booking Request — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** After the Customer accepts the Price, code shows up to 4 free Slot chips (plus "Other times"); a tap on a Slot chip makes a `requested` Booking (12 h) under the capacity lock, and the Chat Page shows "Request sent ✓".

**Architecture:** `bookings` gets one new capacity write, `create_request`, built like `book_for_customer`: capacity lock first, then the caller's callback (inbox locks the chat and checks the Agent still has it), then quote checks, idempotency (`UNIQUE (quote_id)`), anti-hoarding counts, the Slot recount, and the insert. The `agent` turn reads the free Slots in Transaction 1 (`context.read_facts`), the `BookingFlow` builds the Slot chips and the new `sent` step, and a Slot tap runs the request as a code action (`run_action`) before any AI call. The poll snapshot gets the chat's Booking state, composed by `inbox` calling `bookings`.

**Tech Stack:** FastAPI, SQLAlchemy 2, Alembic, Postgres, pytest (backend tests in WSL); Next.js, openapi-typescript, vitest (frontend tests in Windows PowerShell).

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 6.6"; `docs/agent-architecture-v2.md` (layers 2 and 3); ARCHITECTURE-SPINE AD-9 (anti-hoarding), AD-15 (lock order).

## Global Constraints

- The model never books and never sees a Slot it could pick: only a real Slot chip tap makes a request (AR-13). The client sends only `seq` + `index` (Story 6.5 `ChipRef`).
- Lock order (AD-15): capacity lock FIRST, then the chat row (`inbox.lock_chat_for_agent`). `bookings` owns this order, through a callback, like `book_for_customer`.
- Request expiry: `REQUEST_TTL = timedelta(hours=12)` in `bookings/service.py` (spec: "`expires_at` 12 h later").
- Anti-hoarding constants in `bookings/service.py` (AR-24, this story fixes them): `MAX_OPEN_REQUESTS_PER_CHAT = 1`, `MAX_OPEN_REQUESTS_PER_VISITOR = 2`, `MAX_OPEN_REQUESTS_PER_IP = 10` (10, not 2: Indian carriers put many phones behind one IP, CGNAT; same reason as the per-IP send limit). Checked inside the lock. "Open request" = state `requested` and `expires_at > now`.
- Client IP (decision 2026-12-08): each Customer send stores `sha256(ip).hexdigest()` on `conversations.client_ip_hash`. No raw IP is stored anywhere. The request copies it onto the Booking.
- At most 4 Slot chips, then an "Other times" chip when more free Slots exist (FR-17, UX-DR9). No free Slot → a "Talk to the team" chip.
- Exact copy: `Sorry, that time was just taken. Here are other times:` (UX-DR21). Banner: `Request sent ✓ {Business} will confirm soon. You'll see the update here.` Chip labels: `Other times`, `Talk to the team`.
- Slot chip label on the Business clock: `Today 4:30 pm`, `Tomorrow 10:00 am`, else `Wed 10 Dec, 10:00 am` (English, fixed names; not `strftime("%a")`).
- Each code action runs through `agent.actions.run_action` (own short transaction, 2 s lock timeout).
- A changed prompt is a new file: `reply.v5.md`; `reply.v4.md` stays.
- Logs and spans: no Slot time, no ids, no IP hash, no Message text (AD-13).

## Review Focus

1. Two Customers tap the same last Slot at once → one `requested` Booking, the other gets the "just taken" copy with new chips. (Task 2 race test `test_two_requests_for_last_slot_one_wins`.)
2. A double tap (the same Slot chip twice, two turns) → still one Booking: the second call returns the first one. (Task 2 `test_repeat_call_returns_same_booking`.)
3. A Slot chip tapped after a person took the chat → no Booking. (Task 4 `test_slot_tap_after_take_over_books_nothing`.)
4. A Customer delete after a request → the delete still works (Booking, quote, chat all gone). (Task 2 `test_customer_delete_with_request`.)
5. A Slot taken AND no other free Slot → a clear copy, "Talk to the team" chip, never "Here are other times:" with no chips. (Task 4 `test_taken_with_no_other_slot`.)

---

## File map (learning levels)

| File | Level | Job |
|---|---|---|
| `backend/migrations/versions/0015_booking_requests.py` | BOILERPLATE | new columns |
| `backend/app/modules/bookings/models.py` | CORE | `Booking.quote_id`, `address`, `visitor_token_id`, `client_ip_hash` |
| `backend/app/modules/inbox/models.py` | STANDARD | `Conversation.client_ip_hash` |
| `backend/app/core/client_ip.py` | STANDARD | `ip_hash()` |
| `backend/app/modules/inbox/service.py`, `router.py` | CORE | store the IP hash on send; `lock_chat_for_request` |
| `backend/app/modules/bookings/schemas.py` | STANDARD | `RequestChoice`, `RequestFor` |
| `backend/app/modules/bookings/repository.py` | CORE | `by_quote`, `open_requests_count`, `newest_for_chat` |
| `backend/app/modules/bookings/service.py` | CORE | `create_request`, `TooManyOpenRequests`, `free_slots_for_chat`, `chat_booking_state` |
| `backend/app/modules/inbox/schemas.py` | CORE | `SlotChip`; `ActionChip.action` gets `other_times`, `talk_to_team`; snapshot `booking_state` |
| `backend/app/modules/agent/flow.py` | CORE | `SlotTime`, `sent` step, Slot chips, `slot_label` |
| `backend/app/modules/agent/context.py` | CORE | read Slot times; "Other times" cursor |
| `backend/app/modules/agent/requests.py` (new) | CORE | `settle_request`: the Slot tap code action |
| `backend/app/modules/agent/turn.py` | CORE | wiring: talk_to_team, taken copy |
| `backend/app/modules/agent/prompts/reply.v5.md`, `prompts.py` | STANDARD | slot and sent step words |
| `backend/app/modules/inbox/poll.py` | STANDARD | snapshot `booking_state` |
| `frontend/src/api/schema.d.ts` | BOILERPLATE | generated |
| `frontend/src/components/ChatPanel.tsx`, `src/lib/useLiveThread.ts` | STANDARD | banner; snapshot shape |

Backend tests: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest <path> -q`.
Frontend: in PowerShell, `cd frontend; npx vitest run <path>`.

---

### Task 1: The data: new columns, and the IP hash on each send (CORE)

**Files:**
- Create: `backend/migrations/versions/0015_booking_requests.py`
- Modify: `backend/app/modules/bookings/models.py`, `backend/app/modules/inbox/models.py`, `backend/app/core/client_ip.py`, `backend/app/modules/inbox/service.py` (`receive_message`), `backend/app/modules/inbox/router.py:125`
- Test: `backend/tests/integration/test_bookings_table.py`, `backend/tests/integration/test_chat_messages.py`, `backend/tests/unit/test_client_ip.py` (add or extend)

**Interfaces:**
- Produces: `Booking.quote_id: uuid.UUID | None`, `Booking.address: str | None`, `Booking.visitor_token_id: uuid.UUID | None`, `Booking.client_ip_hash: str | None`; `Conversation.client_ip_hash: str | None`; `core.client_ip.ip_hash(ip: str) -> str`; `inbox.service.receive_message(session, channel, data, client_ip: str)`.

Migration 0015 (names written out by hand, like 0014):
- `bookings.quote_id` uuid NULL; FK `(business_id, quote_id)` → `price_quotes(business_id, id)` name `fk_bookings_business_id_price_quotes`; `UNIQUE (quote_id)` name `uq_bookings_quote_id` (NULLs do not clash: phone-in Bookings have none).
- `bookings.address` text NULL; `bookings.visitor_token_id` uuid NULL, FK `(business_id, visitor_token_id)` → `visitor_tokens(business_id, id)` name `fk_bookings_business_id_visitor_tokens`; `bookings.client_ip_hash` text NULL.
- `conversations.client_ip_hash` text NULL.
- Downgrade drops them in reverse.

- [ ] **Step 1: Write the failing tests**
  - `test_bookings_table.py::test_quote_id_is_unique`: two Bookings with the same `quote_id` → `IntegrityError`.
  - `test_bookings_table.py::test_quote_id_must_be_same_business`: a Booking in Business A pointing at a quote of Business B → `IntegrityError`.
  - `test_client_ip.py::test_ip_hash_is_sha256_hex`: `ip_hash("1.2.3.4") == hashlib.sha256(b"1.2.3.4").hexdigest()`.
  - `test_chat_messages.py::test_send_stores_ip_hash_not_ip`: a send from IP `203.0.113.7` (use the test client's `X-Forwarded-For` the way other tests in that file set the IP) → `conversation.client_ip_hash == ip_hash("203.0.113.7")`, and the text `203.0.113.7` is in no column of the row.
  - `test_chat_messages.py::test_newest_send_ip_wins`: two sends from two IPs → the hash of the second.
- [ ] **Step 2: Run them; expect FAIL** (no column / no function).
- [ ] **Step 3: Implement.** Migration, model columns, `ip_hash`. `receive_message` gets `client_ip: str` and sets `conversation.client_ip_hash = ip_hash(client_ip)` right after step 1 (the row is locked), also for a retry (it is the same browser). Router passes `client_ip(request)`. Fix the 3 test callers of `receive_message`.
- [ ] **Step 4: Run** `tests/integration/test_bookings_table.py tests/integration/test_chat_messages.py tests/integration/test_migrations.py tests/unit/test_client_ip.py`; expect PASS.
- [ ] **Step 5: Commit** `feat(bookings): request columns and the chat's IP hash (Story 6.6)`.

**Checkpoint (CORE).**

---

### Task 2: `bookings.create_request` — the capacity write (CORE)

**Files:**
- Modify: `backend/app/modules/bookings/schemas.py`, `repository.py`, `service.py`; `backend/app/modules/inbox/service.py` (new `lock_chat_for_request`)
- Test: `backend/tests/integration/test_booking_requests.py` (new), `backend/tests/integration/test_delete_customer_bookings.py`, `backend/tests/unit/test_capacity_writer_guard.py` (update the allowed caller list if needed)

**Interfaces:**
- Consumes: Task 1 columns.
- Produces:
  - `bookings.schemas.RequestChoice(BaseModel)`: `quote_id: uuid.UUID`, `starts_at: datetime`.
  - `bookings.schemas.RequestFor` (frozen dataclass): `customer_id`, `conversation_id`, `address: str | None`, `visitor_token_id: uuid.UUID`, `client_ip_hash: str | None`.
  - `bookings.service.create_request(session, choice: RequestChoice, lock_chat: Callable[[], RequestFor]) -> BookingOut` (BookingOut built with `Actor`-free status: pass no permissions, so `actions=[]`).
  - `bookings.service.TooManyOpenRequests(AppError)`: 409, code `too_many_open_requests`, field `limit: Literal["chat", "visitor", "ip"]` kept on the instance for the log.
  - `bookings.service.free_slots_for_chat(session, service_id: uuid.UUID) -> list[SlotOut]`: no Role check (the Agent has no User); the same `_free_slots` path; NotFound for an inactive Service.
  - `bookings.service.chat_booking_state(session, conversation_id) -> BookingState | None`: the effective state (`status_of`) of the chat's newest Booking (biggest id), or None.
  - `inbox.service.lock_chat_for_request(session, conversation_id) -> RequestFor`: calls `lock_chat_for_agent` (raises `ChatTaken`), returns the facts from the row and its Customer.
  - Repository: `BookingRepository.by_quote(quote_id) -> Booking | None`; `open_requests(now, where) -> int` (count of `state = 'requested' AND expires_at > now AND <where>`); `newest_for_chat(conversation_id) -> Booking | None`; `QuoteRepository.usable(quote_id, conversation_id, now) -> PriceQuote | None` (accepted, unexpired, this chat).

`create_request` steps, in this order (docstring lists them like `book_for_customer`):
1. `_locked_repository(session)` — capacity lock first (no Role check: no User; same reason as `link_customer_phone`).
2. `who = lock_chat()` — the chat row lock and the FR-21 check, under the capacity lock.
3. The quote: `QuoteRepository.usable(choice.quote_id, who.conversation_id, now)`; None → `NotFound` (not accepted, expired, or another chat's).
4. Idempotent: `by_quote(quote_id)` exists → return it (no recount: its own Slot would look taken).
5. Anti-hoarding: chat ≥ 1, visitor token ≥ 2, IP hash ≥ 10 (IP skipped when the hash is None) → `TooManyOpenRequests(limit)`.
6. The recount: `choice.starts_at` must be in `_free_slots` for the quote's Service → else `SlotUnavailable`. (Inactive Service → NotFound from `get_active_service`.)
7. Insert: `state="requested"`, `ends_at = start + duration`, Price from the QUOTE, `expires_at = now + REQUEST_TTL`, `quote_id`, `address`, `visitor_token_id`, `client_ip_hash`, `technician_membership_id=None`. Then `_record_write(..., "booking.requested", {"from_conversation": True})` (bumps the chat version).

- [ ] **Step 1: Write the failing tests** (`test_booking_requests.py`, reuse `tests/integration/booking_helpers.py` and the quote helpers from `test_price_quotes.py`; tell the user the behaviour before each one):
  - `test_request_saves_requested_booking_with_12h_expiry`: state `requested`, `expires_at == now + 12 h`, `price_paise` == the quote's Price even after the Service Price changed, `address` copied, no Technician.
  - `test_refuses_quote_not_accepted` / `test_refuses_expired_quote` / `test_refuses_other_chats_quote`: each → `NotFound`, no Booking.
  - `test_repeat_call_returns_same_booking`: two calls → same `booking_id`, one row.
  - `test_slot_taken_raises_slot_unavailable`: a confirmed Booking fills the only Technician at that time → `SlotUnavailable`.
  - `test_request_holds_its_slot`: after the request, `free_slots_for_chat` no longer lists that start.
  - `test_second_open_request_in_chat_refused`: a second accepted quote in the same chat → `TooManyOpenRequests` with `limit == "chat"`.
  - `test_visitor_limit` (3rd open request from 3 chats of one visitor token → `"visitor"`), `test_ip_limit` (11th open request from 11 visitors with one IP hash → `"ip"`), `test_expired_request_does_not_count`.
  - `test_chat_taken_books_nothing`: callback raises `ChatTaken` → nothing saved.
  - `test_two_requests_for_last_slot_one_wins`: like `test_booking_race.py`: two threads, two chats, one free Slot → one Booking, one `SlotUnavailable`.
  - `test_chat_booking_state`: None → `requested` → `expired` (move the clock past `expires_at`).
  - `test_delete_customer_bookings.py::test_customer_delete_with_request`: a request on the chat → the Customer delete returns 1 deleted Booking and no error.
- [ ] **Step 2: Run them; expect FAIL** (no `create_request`).
- [ ] **Step 3: Implement** the schemas, repository methods, `inbox.lock_chat_for_request`, and the service functions above. Update the module header comment in `bookings/service.py`. If `test_capacity_writer_guard.py` lists who may call `_locked_repository`, add `create_request` with a one-line reason.
- [ ] **Step 4: Run** `tests/integration/test_booking_requests.py tests/integration/test_delete_customer_bookings.py tests/unit/test_capacity_writer_guard.py tests/integration/test_booking_race.py`; expect PASS.
- [ ] **Step 5: Commit** `feat(bookings): create_request under the capacity lock, with anti-hoarding (Story 6.6)`.

**Checkpoint (CORE).**

---

### Task 3: Slot chips and the `sent` step in `BookingFlow` (CORE, pure)

**Files:**
- Modify: `backend/app/modules/inbox/schemas.py`, `backend/app/modules/agent/flow.py`
- Test: `backend/tests/unit/test_agent_flow.py` (extend), `backend/tests/unit/test_inbox_schemas.py` (or where `ChatAction` is tested)

**Interfaces:**
- Produces:
  - `inbox.schemas.SlotChip(BaseModel)`: `type: Literal["slot"]`, `starts_at: datetime`, `label: str`. `ChatAction = ServiceChip | PriceChip | SlotChip | ActionChip`.
  - `ActionChip.action: Literal["no", "other_times", "talk_to_team"]`.
  - `agent.flow.SlotTime` (frozen dataclass): `starts_at: datetime`, `label: str`.
  - `BookingFlow` new fields (defaults keep old callers working): `booking_state: BookingState | None = None`, `slot_times: tuple[SlotTime, ...] = ()`, `slot_taken: bool = False`.
  - `BookingFlow.with_slots(slot_times, slot_taken: bool) -> BookingFlow`, `BookingFlow.with_booking(state) -> BookingFlow`.
  - `SLOT_CHIPS = 4`.
  - `flow.slot_label(starts_at: datetime, tz: ZoneInfo, today: date) -> str`.

Rules:
- `step`: a `requested` or `confirmed` booking_state → `sent` (checked FIRST: the team owns the job now); then collect / price / slot as today.
- `chips()` at `slot`: first 4 `SlotChip`s; plus `ActionChip(action="other_times", label="Other times")` when there are more than 4; no Slot times → only `ActionChip(action="talk_to_team", label="Talk to the team")`. At `sent`: no chips.
- `prompt_blanks()` adds `free_times`: `"shown as buttons"` or `"none"`.

- [ ] **Step 1: Write the failing tests** (tell the user the behaviour before each CORE one):
  - `test_requested_booking_is_sent_step`, `test_expired_booking_is_not_sent` (state `expired` + accepted quote → `slot`).
  - `test_slot_chips_at_most_four_then_other_times` (6 times → 4 SlotChips + Other times), `test_four_slots_no_other_times`, `test_no_slots_talk_to_team`.
  - `test_slot_label`: in `Asia/Kolkata` with today 2026-12-08: same day 16:30 → `Today 4:30 pm`; next day 10:00 → `Tomorrow 10:00 am`; 2026-12-10 12:00 → `Thu 10 Dec, 12:00 pm`; 00:30 → `12:30 am`.
  - `test_free_times_blank` (`"shown as buttons"` / `"none"`).
  - Schemas: a `{"type": "slot", ...}` dict parses as `SlotChip`; `{"type": "action", "action": "book_now"}` is refused.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.** Update the flow header comment (sent comes first).
- [ ] **Step 4: Run** `tests/unit/test_agent_flow.py` and the schema test; expect PASS.
- [ ] **Step 5: Commit** `feat(agent): Slot chips and the sent step (Story 6.6)`.

**Checkpoint (CORE).**

---

### Task 4: The turn: read Slots, run the Slot tap, the taken copy (CORE)

**Files:**
- Create: `backend/app/modules/agent/requests.py`, `backend/app/modules/agent/prompts/reply.v5.md`
- Modify: `backend/app/modules/agent/context.py`, `turn.py`, `prompts.py`
- Test: `backend/tests/integration/test_agent_slots.py` (new; follow `test_agent_price.py` helpers), `backend/tests/unit/test_agent_context.py` (or the file that tests `tapped_chip`)

**Interfaces:**
- Consumes: Task 2 `create_request`, `free_slots_for_chat`, `chat_booking_state`, `inbox.lock_chat_for_request`, `TooManyOpenRequests`; Task 3 flow API.
- Produces:
  - `context.read_slot_times(session, service_id, after: datetime | None) -> tuple[SlotTime, ...]`: `free_slots_for_chat`, keep those starting after `after`, label each with `slot_label` on `business_service.business_clock(session)`.
  - `context.offered_until(history: list[MessageOut]) -> datetime | None`: the latest `SlotChip.starts_at` in the newest Agent Message that carries Slot chips.
  - `read_facts` fills `booking_state` (`chat_booking_state`) and `slot_times` (only when a Service is chosen and the chat is not `sent`; `after = offered_until(history)` only when the tapped chip is `other_times`).
  - `requests.SLOT_TAKEN_TEXT = "Sorry, that time was just taken. Here are other times:"`, `requests.NO_OTHER_SLOT_TEXT = "Sorry, that time was just taken. There is no other free time in the next 7 days."`.
  - `requests.settle_request(conversation_id, flow, tapped: ChatAction | None) -> BookingFlow`: only at step `slot` with a tapped `SlotChip` and a quote. Code action through `run_action`: `bookings_service.create_request(session, RequestChoice(quote_id=flow.quote.quote_id, starts_at=tapped.starts_at), lambda: inbox_service.lock_chat_for_request(session, conversation_id))`. Success → `flow.with_booking("requested")`. `SlotUnavailable` → a second `run_action` that reads `read_slot_times(...)` (no write, so no chat lock), then `flow.with_slots(times, slot_taken=True)`. `TooManyOpenRequests` → log `"booking request refused"` with `extra={"limit": error.limit}` and raise `NoAIReply("hand_off")`.
  - `turn.run_turn` order: `settle_quote` → tapped `talk_to_team` raises `NoAIReply("hand_off")` → `settle_request` → if `flow.slot_taken`: return `TurnResult(SLOT_TAKEN_TEXT or NO_OTHER_SLOT_TEXT, flow.chips())` with no AI call → else AI call 1 as today.
  - `REPLY_PROMPT = _load("reply.v5")`.

`reply.v5.md` = v4 with these changes (no other edits):
- Add `Free times: {free_times}` under `Current step`.
- Replace the `At step slot` paragraph: the Customer accepted the Price. If free times are shown as buttons: ask them to tap the time that suits them, or "Other times" to see more. If free times is none: say there is no free time in the next 7 days, and that they can tap "Talk to the team". Never write a time or a date yourself.
- Add `At step sent`: the booking request is sent. Thank them and say the team will confirm soon, in this chat. Never write the time or the date.
- Replace "Never offer a visit time. The team confirms the time." with "Never write a visit time or date. The times are buttons made by the system."

- [ ] **Step 1: Write the failing tests** (`test_agent_slots.py`; tell the user the behaviour before each one):
  - `test_accept_reply_shows_slot_chips`: tap Accept → the reply has ≤ 4 `slot` chips (+ Other times when more), and the model's system prompt has no Slot time.
  - `test_slot_tap_makes_request`: tap chip 0 → one `requested` Booking at that start; the reply has no chips; the step logged is `sent`.
  - `test_other_times_shows_later_slots`: tap Other times → the first new chip starts after the last old chip.
  - `test_slot_taken_says_sorry_with_new_chips`: fill the Slot between the reply and the tap → reply text == `SLOT_TAKEN_TEXT`, new chips, the old time not among them, 0 AI calls.
  - `test_taken_with_no_other_slot`: the only Slot is taken → `NO_OTHER_SLOT_TEXT` and one `talk_to_team` chip.
  - `test_no_free_slot_shows_talk_to_team`: no Working Hours → chip `Talk to the team`.
  - `test_talk_to_team_tap_hands_off`: tap it → Conversation `handoff`, Handoff copy.
  - `test_slot_tap_after_take_over_books_nothing`: take over before the turn's code action → no Booking (reuse `take_over` and the `RecordingAI` pattern from 6.5's take-over test).
  - `test_request_limit_hands_off`: a second visitor-limit case reaches `TooManyOpenRequests` → handoff, a `booking request refused` log line with `limit`, and no IP hash or id in it.
  - `test_reply_failure_keeps_booking`: the speak call fails after the request (FakeAI raises) → the Booking stays and `chat_booking_state` is `requested` (AR-4).
  - Unit: `test_offered_until` (newest Agent Message with Slot chips wins; None without).
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement** `requests.py`, the `context.py` and `turn.py` changes, `reply.v5.md`, `prompts.py` (comment: v5 = Story 6.6 slot and sent steps). Update the `turn.py` and `actions.py` header comments (the Booking Request is now a real code action).
- [ ] **Step 4: Run** `tests/integration/test_agent_slots.py tests/integration/test_agent_price.py tests/integration/test_agent_reply.py tests/unit`; expect PASS.
- [ ] **Step 5: Commit** `feat(agent): Slot chips in the turn and the Slot tap code action (Story 6.6)`.

**Checkpoint (CORE).**

---

### Task 5: The snapshot and the Chat Page banner (STANDARD)

**Files:**
- Modify: `backend/app/modules/inbox/schemas.py` (`ChatSnapshot`), `backend/app/modules/inbox/poll.py`; `frontend/src/api/schema.d.ts` (regenerate), `frontend/src/components/ChatPanel.tsx`, `frontend/src/lib/useLiveThread.ts:111`
- Test: `backend/tests/integration/test_chat_poll.py`, `frontend/src/components/ChatPanel.test.tsx` (or the existing ChatPanel test file)

**Interfaces:**
- Consumes: Task 2 `chat_booking_state`.
- Produces: `ChatSnapshot.booking_state: BookingState | None`; frontend `REQUEST_SENT_TEXT(businessName)`.

- [ ] **Step 1: Write the failing tests.**
  - `test_chat_poll.py::test_snapshot_has_booking_state`: no Booking → `None`; after `create_request` → `"requested"`; and the request bumped the version, so a poll with the old cursor gets `changed: true`.
  - ChatPanel: with `snapshot.booking_state === "requested"` it shows `Request sent ✓ Sharma Repairs will confirm soon. You'll see the update here.` in a `role="status"` element; with `null` it does not.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.** `poll_conversation` sets `booking_state=bookings_service.chat_booking_state(session, conversation.id)` (inbox calls bookings: AR-12). Regenerate the API types the way the repo does it (see the last `chore(api): regenerate OpenAPI types` commit). In `useLiveThread.ts` keep `booking_state` from the current snapshot when it rebuilds one. The banner sits above the chips, outside the `role="log"` list.
- [ ] **Step 4: Run** `tests/integration/test_chat_poll.py` (WSL) and `npx vitest run` (PowerShell), plus `npx tsc --noEmit`; expect PASS.
- [ ] **Step 5: Commit** `feat(chat): Booking state in the snapshot and the Request sent banner (Story 6.6)`.

---

### Task 6: Docs, status, full suite (BOILERPLATE)

- [ ] **Step 1:** `docs/agent-architecture-v2.md`: mark Story 6.6 parts done (Slot chips, `create_request`, `sent`). `epics.md` Story 6.6: a short "Notes for later stories" line (6.8 shows requests to the team; the hourly sweep still writes `expired`; the accepted quote lasts 24 h, so a chat at `slot` for over 24 h goes back to `price`).
- [ ] **Step 2:** `sprint-status.yaml`: `6-6-...: done` (on this branch, before merge; main is protected).
- [ ] **Step 3:** Full backend suite in 3 parts (unit; integration in two halves), then frontend `npx vitest run`, `npx tsc --noEmit`, lint. All PASS.
- [ ] **Step 4: Commit** `docs: Story 6.6 status and notes`.
- [ ] **Step 5:** Opus whole-branch review; fix findings; mattpocock code review; open PR (closes #32).
