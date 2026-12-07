# Story 6.5 — The Customer sees and accepts the Price — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When all booking details are saved, code makes a Price quote, the reply shows an "Accept ₹X" chip and a "No" chip, and only a real tap on "Accept" marks the quote accepted.

**Architecture:** `bookings` owns a new tenant table `price_quotes` and three front-door functions (`quote_price`, `current_quote`, `accept_quote`). `inbox` copies a tapped chip from the newest Agent Message onto the Customer Message (the client sends only `seq` + `index`). The `agent` job reads the quote in Transaction 1, runs the accept and the quote creation in their own short transactions (no AI involved), derives the step from the quote, and builds the Price chips. The model never sees the Price.

**Tech Stack:** FastAPI, SQLAlchemy 2, Alembic, Postgres, pytest (backend tests in WSL); Next.js, openapi-typescript, vitest (frontend tests in Windows PowerShell).

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 6.5"; `docs/agent-architecture-v2.md` (layers 2 and 3); ARCHITECTURE-SPINE AD-8, AD-9.

## Global Constraints

- The Price never goes to the model: not in the system prompt, not in a tool result (AR-13).
- Only a chip tap accepts a quote. No tool can accept. The client never sends a `quote_id` or an amount (AR-13).
- Chip copy (exact): price chip label `Accept ₹X` (Indian digit groups, no `.00` for whole rupees, like `frontend/src/lib/money.ts` `formatRupees`); the other chip label `No`; note under the chips `Final price after inspection. Parts extra.` (UX-DR8).
- Quote expiry: `QUOTE_TTL = timedelta(hours=24)`, a fixed constant in `bookings` (AR-24 says each story fixes its number). Decision: 24 h covers "see the Price today, pick a time later today or tomorrow"; a Booking Request (Story 6.6) then has its own 12 h.
- `price_quotes` is a tenant table owned by `bookings`: composite foreign keys `(business_id, x_id)` like every tenant link (AD-3). `bookings` never imports `inbox`.
- Each code action (accept, make quote) runs in its own short transaction with `set_lock_timeout(session, 2)`. A database error ends the turn with reason `tool_failed` (FR-22 copy).
- A changed prompt is a new file: `reply.v4.md`; `reply.v3.md` stays.
- Logs and spans: no Price, no ids of quotes, no Message text (AD-13).
- `SlotChip` is NOT added here: its shape belongs to Story 6.6 (free Slots). This story adds `PriceChip` and `ActionChip`.

## Review Focus

1. A tap on "Accept" after the quote expired → nothing is accepted; the step stays `price`; a fresh quote and fresh chips go out. (Task 4 test `test_expired_quote_tap_makes_a_new_quote`.)
2. A tap on a chip from an OLDER Agent Message, or after a team or system Message → plain text, nothing copied, nothing accepted. (Task 2 tests.)
3. A forged tap: unknown `seq`, `index` out of range, a Customer Message's `seq` → 201 with plain text, never a 500. (Task 2 tests.)
4. The Service was deactivated after the quote was accepted → step goes back to `collect`; after a new Service is chosen, the old accepted quote does not count. (Task 1 test `test_current_quote_is_per_service` + Task 3 unit test.)
5. A Customer delete with a quote on their chat still works (the quote goes with the chat). (Task 1 test `test_customer_delete_removes_quotes`.)

---

## File map (learning levels)

| File | Level | Job |
|---|---|---|
| `backend/app/modules/bookings/models.py` | CORE | `PriceQuote` model |
| `backend/migrations/versions/0014_price_quotes.py` | BOILERPLATE | creates the table |
| `backend/app/modules/bookings/repository.py` | CORE | `QuoteRepository` (guarded accept) |
| `backend/app/modules/bookings/schemas.py` | STANDARD | `QuoteOut` |
| `backend/app/modules/bookings/service.py` | CORE | `quote_price`, `current_quote`, `accept_quote` |
| `backend/app/modules/inbox/schemas.py` | CORE | `ChipRef`, `ChatSendIn`, `PriceChip`, `ActionChip`, `ChatAction` union |
| `backend/app/modules/inbox/service.py` | CORE | chip copy in `receive_message`; `chosen_service_id` |
| `backend/app/modules/inbox/repository.py` | STANDARD | `MessageRepository.by_seq` |
| `backend/app/modules/inbox/router.py` | STANDARD | chat route takes `ChatSendIn` |
| `backend/app/modules/agent/flow.py` | CORE | `BookingFlow` gets the quote: step, Price chips; `format_rupees` |
| `backend/app/modules/agent/quotes.py` (new) | CORE | `accept_tapped`, `ensure_quote` (own short transactions) |
| `backend/app/modules/agent/context.py` | CORE | facts get `quote` and `tapped` |
| `backend/app/modules/agent/turn.py`, `reply.py` | CORE | wiring |
| `backend/app/modules/agent/prompts/reply.v4.md`, `prompts.py` | STANDARD | price and slot step words |
| `frontend/src/api/schema.d.ts` | BOILERPLATE | generated |
| `frontend/src/components/QuickReplies.tsx`, `ChatPanel.tsx` | STANDARD | union chips, note, send `chip` |
| `frontend/src/lib/useSends.ts`, `useLiveThread.ts`, `chatPoll.ts` | STANDARD | carry `chip` through send and retry |

Backend test commands run in WSL: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest <path> -q`.
Frontend: in PowerShell, `cd frontend; npx vitest run <path>`.

---

### Task 1 (CORE): `bookings` stores and accepts quotes

**Files:**
- Modify: `backend/app/modules/bookings/models.py`, `repository.py`, `schemas.py`, `service.py`
- Create: `backend/migrations/versions/0014_price_quotes.py`
- Test: `backend/tests/integration/test_price_quotes.py` (new)

**Interfaces:**
- Produces:
  - `QuoteOut(BaseModel)`: `quote_id: uuid.UUID`, `service_id: uuid.UUID`, `price_paise: int`, `expires_at: datetime`, `accepted: bool`.
  - `bookings_service.QUOTE_TTL = timedelta(hours=24)`
  - `quote_price(session, conversation_id: uuid.UUID, service_id: uuid.UUID) -> QuoteOut` — reuses `current_quote(...)` if there is one; else inserts a quote with the active Service's `price_paise` and `expires_at = clock.now + QUOTE_TTL`. Raises `NotFound` for an inactive or foreign Service (from `business_service.get_active_service`).
  - `current_quote(session, conversation_id, service_id) -> QuoteOut | None` — the newest quote for this Conversation AND this Service with `expires_at > now`, accepted or not.
  - `accept_quote(session, conversation_id, quote_id) -> bool` — True when the quote is accepted after the call (now or earlier); False for expired, unknown, or another Conversation's quote.
  - Time: `business_service.business_clock(session).now` (tests freeze it with the `fixed_clock` fixture).

- [ ] **Step 1: Write the failing tests** in `test_price_quotes.py` (use `make_shop`, `fixed_clock`, `new_customer`, and a Conversation row for that Customer; one helper `quote(...)` per call, each in its own transaction inside `tenant_scope`):
  - `test_quote_stores_service_price_and_expiry`: `q.price_paise == SERVICE price`, `q.expires_at == NOW + QUOTE_TTL`, `q.accepted is False`.
  - `test_second_quote_reuses_open_quote`: two calls → same `quote_id`; one row in `price_quotes`.
  - `test_expired_quote_is_not_reused`: move `_now` past `expires_at` → new `quote_id`; `current_quote` returns the new one.
  - `test_current_quote_is_per_service`: quote for Service A, accept it; `current_quote(conv, B) is None`.
  - `test_price_change_after_quote_keeps_quoted_price`: Owner changes the Service Price → `current_quote(...).price_paise` is the old one.
  - `test_accept_marks_quote_accepted_once`: `accept_quote` → True; again → True; `current_quote(...).accepted is True`.
  - `test_accept_refuses_expired_quote`: past expiry → False.
  - `test_accept_refuses_other_conversations_quote`: quote on chat 1, accept with chat 2's id → False.
  - `test_quote_is_invisible_to_other_business`: from Business B, `current_quote` → None and `accept_quote` → False.
  - `test_inactive_service_cannot_be_quoted`: deactivated Service → `NotFound`.
  - `test_customer_delete_removes_quotes`: quote on the Customer's chat, then `bookings_service.delete_for_customer(...)` with inbox's delete (as in `test_inbox_delete_customer.py`) succeeds and `price_quotes` is empty.

- [ ] **Step 2: Run them to see them fail**
  Run: `... uv run pytest tests/integration/test_price_quotes.py -q` → FAIL (import errors).

- [ ] **Step 3: Implement**
  - `PriceQuote(TenantModel)`, table `price_quotes`: `id` (uuid7), `conversation_id` (NOT NULL), `service_id`, `price_paise` (CHECK `> 0`), `expires_at` timestamptz, `accepted_at` timestamptz NULL, `created_at`. `UniqueConstraint("business_id", "id")`; FK `(business_id, conversation_id)` → conversations **ON DELETE CASCADE** (a quote means nothing without its chat; so the Customer delete in `inbox` removes it, and `bookings` still never touches `conversations`); FK `(business_id, service_id)` → services; index `(business_id, conversation_id)`.
  - Migration `0014`, written out by hand like `0011` (constraint names, CHECK text copied).
  - `QuoteRepository(TenantRepository[PriceQuote])`: `newest_open(conversation_id, service_id, now) -> PriceQuote | None`; `accept(quote_id, conversation_id, now) -> bool` = one guarded `update_where({"accepted_at": now}, id ==, conversation_id ==, accepted_at IS NULL, expires_at > now) == 1`; if 0 rows, return whether that quote is in this Conversation, accepted, and unexpired.
  - The three service functions above. No capacity lock (a quote takes no capacity) and no version bump (the chips travel on the reply, which bumps).

- [ ] **Step 4: Run the tests** → PASS. Also `uv run pytest tests/integration/test_migrations.py tests/integration/test_inbox_delete_customer.py -q` → PASS, and `uv run lint-imports` → no broken contract.

- [ ] **Step 5: Commit** `feat(bookings): price quotes with expiry and a guarded accept`

**Checkpoint (CORE):** stop; explain the guarded `UPDATE` and the cascade in 3 lines.

---

### Task 2 (CORE): `inbox` copies the tapped chip

**Files:**
- Modify: `backend/app/modules/inbox/schemas.py`, `service.py`, `repository.py`, `router.py`
- Test: `backend/tests/integration/test_chip_tap.py` (new), `backend/tests/unit/test_inbox_schemas.py`

**Interfaces:**
- Produces:
  - `PriceChip`: `type: Literal["price"]`, `quote_id: uuid.UUID`, `label: str`.
  - `ActionChip`: `type: Literal["action"]`, `action: Literal["no"]`, `label: str` (Stories 6.6/6.7 add more actions).
  - `ChatAction = Annotated[ServiceChip | PriceChip | ActionChip, Field(discriminator="type")]`.
  - `ChipRef`: `seq: int (ge=1)`, `index: int (ge=0, le=9)`.
  - `ChatSendIn(SendMessageIn)`: `chip: ChipRef | None = None`. Only the Customer route uses it; the team reply keeps `SendMessageIn`.
  - `receive_message(session, channel, data: ChatSendIn)`.
  - `chosen_service_id(session, conversation_id) -> uuid.UUID | None` — the chat's saved Service (for `agent`).
  - `MessageRepository.by_seq(conversation_id, seq) -> Message | None`.

- [ ] **Step 1: Write the failing tests**
  - Unit: `test_chat_action_union_picks_by_type` — `TypeAdapter(ChatAction)` reads `{"type":"price",...}` as `PriceChip`, `{"type":"action","action":"no","label":"No"}` as `ActionChip`; `{"type":"price"}` without `quote_id` fails.
  - Integration (save an Agent reply with `save_agent_reply(..., actions=[price_chip, no_chip])`, then send):
    - `test_tap_copies_the_real_chip`: send with `chip=ChipRef(seq=agent_seq, index=0)` → the saved Customer Message's `actions == [price_chip]` (with the server's `quote_id`).
    - `test_tap_on_older_agent_message_is_plain_text`: a newer Agent Message exists → `actions == []`.
    - `test_tap_after_team_message_is_plain_text`: a team reply after the Agent Message → `actions == []`.
    - `test_tap_with_bad_index_or_seq_is_plain_text` (parametrize: index 5, unknown seq 99, the Customer's own seq) → 201 through the HTTP route, `actions == []`.

- [ ] **Step 2: Run** → FAIL.

- [ ] **Step 3: Implement** — in `receive_message`, read `newest_seqs` before step 4; `actions = _tapped_chip(session, conversation.id, data.chip, seqs)` returns `[chip_dict]` only when the row at `chip.seq` is `author_type == "agent"`, `chip.seq == seqs.reply` (the newest Business-side Message), and `index < len(row.actions)`; else `[]`. Pass `actions=` into the Customer `Message(...)`. Router's `send_chat_message` takes `ChatSendIn`. Update the comment on `ChatAction`.

- [ ] **Step 4: Run** the two test files + `tests/integration/test_chat_messages.py tests/integration/test_inbox_service.py` → PASS.

- [ ] **Step 5: Commit** `feat(inbox): a chip tap sends seq and index; inbox copies the real chip`

**Checkpoint (CORE):** why the client may not send the `quote_id` itself.

---

### Task 3 (CORE): the step engine knows the quote

**Files:**
- Modify: `backend/app/modules/agent/flow.py`
- Test: `backend/tests/unit/test_agent_flow.py`

**Interfaces:**
- Consumes: `QuoteOut` (Task 1).
- Produces:
  - `BookingFlow` gets a field `quote: QuoteOut | None = None` (the open quote for the chosen Service). `.step`: missing → `collect`; no quote or not accepted → `price`; accepted → `slot`.
  - `.chips()`: at `price` with a quote: `[{"type": "price", "quote_id": str(q.quote_id), "label": f"Accept {format_rupees(q.price_paise)}"}, {"type": "action", "action": "no", "label": "No"}]`; Service chips unchanged; else `[]`.
  - `format_rupees(paise: int) -> str` — `"₹1,499"`, `"₹1,00,000"`, `"₹499.50"`.

- [ ] **Step 1: Write the failing tests**
  - `test_unaccepted_quote_means_price`, `test_no_quote_means_price`, `test_accepted_quote_means_slot`, `test_missing_details_beat_an_accepted_quote` (→ `collect`).
  - `test_price_chips_carry_quote_and_no`: exact list above for `price_paise=149900`.
  - `test_no_price_chips_without_a_quote`, `test_no_price_chips_at_slot`.
  - `test_format_rupees` parametrize: `49900→"₹499"`, `149900→"₹1,499"`, `10000000→"₹1,00,000"`, `49950→"₹499.50"`.
  - Update the old tests to pass `quote=None`.

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_agent_flow.py -q` → FAIL.
- [ ] **Step 3: Implement.** `format_rupees`: last 3 digits, then groups of 2 (Indian grouping).
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(agent): step and chips follow the price quote`

---

### Task 4 (CORE): the turn makes and accepts quotes in code

**Files:**
- Create: `backend/app/modules/agent/quotes.py`, `backend/app/modules/agent/prompts/reply.v4.md`
- Modify: `agent/context.py`, `agent/turn.py`, `agent/reply.py`, `agent/prompts.py`
- Test: `backend/tests/integration/test_agent_price.py` (new); `tests/unit/test_agent_context.py`, `tests/unit/test_agent_prompts.py`

**Interfaces:**
- Consumes: Task 1 service functions, Task 2 `chosen_service_id` and copied chip, Task 3 `BookingFlow` (with `quote`).
- Produces:
  - `facts.flow.quote` is filled in `read_facts` (via `current_quote` for `chosen_service_id`, or None when no Service). `TurnFacts` gains `tapped: dict | None` (the chip on the newest Message, if it is a Customer Message with `actions`).
  - `BookingFlow.with_quote(quote: QuoteOut | None) -> BookingFlow` (the flow after an accept or a new quote). `system_prompt(facts, flow)` is unchanged; `prompt_blanks()` never holds the Price.
  - `quotes.accept_tapped(conversation_id, quote_id: uuid.UUID) -> QuoteOut | None` — own short transaction: `accept_quote`, then return `current_quote` for the chosen Service.
  - `quotes.ensure_quote(conversation_id) -> QuoteOut` — own short transaction: `quote_price(session, conversation_id, chosen_service_id(...))`.
  - Both: `set_lock_timeout(session, 2)`; errors propagate; `run_turn` maps `SQLAlchemyError, NotFound` to `NoAIReply("tool_failed")`.

Turn order in `run_turn` (before AI call 1): (a) tapped chip is `type == "price"` → `accept_tapped`; (b) `flow = flow.with_quote(...)`; (c) `flow.step == "price"` and no quote → `ensure_quote`. After a tool save (`flow.after_save`): same check. `record.step_after` and `flow.chips()` use the final flow. `read_facts` puts the quote into `facts.flow`, so `reply._answer_locked` needs no change.

> **As built (differs from the Interfaces above):**
> - `accept_tapped` and `ensure_quote` became ONE function, `quotes.settle_quote(conversation_id, flow, tapped_quote_id) -> BookingFlow`, with private `_accept` and `_make_quote`. A tap accepts only when `tapped_quote_id` equals `flow.quote.quote_id` (the chat's current open quote): stricter than "any tapped Price chip".
> - `TurnFacts.tapped` became `tapped_quote_id: uuid.UUID | None`, found by `context.tapped_quote_id(history)`: the newest Accept tap among the Customer Messages since the last Business-side Message (so a tap then a quick "ok" still counts).
> - Whole-branch review fixes: `after_save` drops the quote (a save may change the Service); `as_turns` shows a tapped Accept as `TAPPED_ACCEPT_TEXT`, so the Price never reaches the model through the history; inbox saves a copied chip's own label as the body; `ChipRef.index` has no upper bound (any index past the chips is plain text, 201).
> - Task 2's `_tapped_chip(messages, conversation_id, chip)` reads `newest_seqs` itself.

`reply.v4.md` = v3 plus, replacing the "At step price" line:
- At step price: all details are saved. The Customer sees the Price under your reply, with an Accept button and a No button. Ask them to check the Price and tap Accept to go on. Never write the Price or any amount yourself.
- If the Customer says no, asks for a lower price, or asks about the price: do not change the Price and do not promise a discount. Say the team can answer price questions, and offer to connect them to the team. If they agree, call hand_off.
- At step slot: the Customer accepted the Price. Thank them and say that the team will confirm a visit time soon.

- [ ] **Step 1: Write the failing tests** (`test_agent_price.py`, using the `chat` fixture, `add_service`, `save_all_details` from `test_agent_reply.py`, `FakeAI`):
  - `test_price_step_reply_carries_price_chips`: details complete → the saved reply's `actions` == `[price chip with the quote's id and "Accept ₹499", no chip]`; one row in `price_quotes`.
  - `test_repeated_turn_reuses_the_quote`: two turns at step price → one quote row, same `quote_id` on both replies.
  - `test_details_completed_this_turn_get_price_chips`: last detail saved by the tool in this turn → the reply carries the Price chips.
  - `test_tap_accept_marks_quote_accepted`: send with the chip ref → after the turn, `current_quote(...).accepted is True`, step logged `price → slot`, reply has no chips.
  - `test_typed_accept_text_does_not_accept`: the Customer types "Accept ₹499" (no chip) → still not accepted.
  - `test_no_tool_can_accept`: at step price the offered tools are only `hand_off` (assert on the recorded tool names).
  - `test_expired_quote_tap_makes_a_new_quote`: move the clock past expiry, tap → not accepted; a new quote; the reply's chip carries the new `quote_id`.
  - `test_price_never_in_prompt`: record the system prompt sent to the AI at step price → `"499" not in system`.
  - `test_quote_db_error_is_tool_failed`: patch `bookings_service.quote_price` to raise `OperationalError` → FR-22 fallback saved, log reason `tool_failed`.
  - Unit: `test_flow_with_quote` cases in `test_agent_flow.py`; `test_reply_prompt_is_v4` in `test_agent_prompts.py`.

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** as in Interfaces. Point `REPLY_PROMPT` at `reply.v4`.
- [ ] **Step 4: Run** `tests/integration/test_agent_price.py tests/integration/test_agent_reply.py tests/integration/test_agent_tools.py tests/unit` → PASS; `uv run lint-imports` → OK.
- [ ] **Step 5: Commit** `feat(agent): code makes the quote and accepts it on a tap`

**Checkpoint (CORE):** trace one tap from the button to `accepted_at`.

---

### Task 5 (STANDARD): the Chat Page sends the tap and shows the Price chip

**Files:**
- Modify: `frontend/openapi.json` + `frontend/src/api/schema.d.ts` (generated: `cd backend; uv run python -m app.export_openapi > ../frontend/openapi.json` as the repo does today, then `npm run gen:api`), `QuickReplies.tsx`, `ChatPanel.tsx`, `lib/useSends.ts`, `lib/useLiveThread.ts`, `lib/chatPoll.ts`
- Test: `frontend/src/components/ChatPanel.test.tsx`, `frontend/src/lib/useSends.test.ts`

**Interfaces:**
- `Post = (body: string, clientMessageId: string, chip?: ChipRef) => ...`; `send(body: string, chip?: ChipRef)`; `Sent.chip?: ChipRef`; `retry(clientMessageId, body)` reuses the stored `chip`.
- `QuickReplies` gets `chips: ChatAction[]` and `onPick(chip, index)`; key by index; when any chip has `type === "price"`, it shows `Final price after inspection. Parts extra.` below the buttons.

- [ ] **Step 1: Write the failing tests**
  - `shows Accept and No chips with the price note`.
  - `tapping Accept sends the label and the chip seq and index` → POST body `{ body: "Accept ₹499", client_message_id, chip: { seq: 2, index: 0 } }`.
  - `a typed message sends no chip`.
  - `useSends`: `retry of a chip send sends the same chip`.
- [ ] **Step 2: Run** `npx vitest run src/components/ChatPanel.test.tsx src/lib/useSends.test.ts` → FAIL.
- [ ] **Step 3: Implement.** The Inbox `post` ignores `chip`.
- [ ] **Step 4: Run** all frontend tests + `npx tsc --noEmit` + lint → PASS.
- [ ] **Step 5: Commit** `feat(chat): Accept and No price chips; a tap sends seq and index`

---

### Task 6 (BOILERPLATE): status and full checks

- [ ] Set `6-5-the-customer-sees-and-accepts-the-price: done` in `_bmad-output/implementation-artifacts/sprint-status.yaml` (on the story branch, before merge).
- [ ] Full backend suite in WSL (in parts: unit, then integration halves) → all pass. Frontend suite → all pass.
- [ ] Commit `chore: Story 6.5 status`.
- [ ] Opus whole-branch review → fix → mattpocock code-review → PR (closes the Story 6.5 issue).
