# Issue #125 — Second booking in the same chat — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** After a chat's Booking is closed (confirmed, completed, declined, expired, cancelled), a new job request in the same chat starts a fresh booking flow (step `collect`) instead of a handoff.

**Architecture:** A "booking round" starts when the chat is created. A new nullable column `conversations.booking_round_started_at` marks the start of a later round. A new Agent tool `start_new_booking` (offered only when the newest Booking is closed) clears the job details (problem, Service), keeps the person's details (name, phone, address), and sets the marker to the database's `now()`. Bookings AND Price quotes created before the marker no longer count for the chat (the step, the quote, and the Chat Page card). Quotes need the filter too: `QuoteRepository.newest_open` skips used quotes, but an accepted-and-unused quote from round 1 lives 24 h (`QUOTE_TTL`) and would skip the Price in round 2 (plan review gap 3).

**Plan review (Opus, 2026-12-18) — gaps fixed in this plan:** prompt rule applies at every step, incl. `price` after a declined/expired Booking (gap 1); a `{new_booking}` prompt blank says whether a new booking is allowed now (gap 2); quote filter by round (gap 3); `ChatDetails.round_started_at` defaults to None (gap 4); test set-up uses `at_slot`/`tap` + `confirm_request`/`decline_request` and `chat.answer` + `turn_lines` (gap 5); eval README/baselines step (gap 8).
**Accepted, out of scope:** the Inbox "expired" pill (`BookingRepository.chat_badges`) still reflects the old round until a new request (gap 6; filtering it needs a cross-module join); FakeAI `fake-book` cannot start a second booking (gap 7; staging uses OpenAI, E2E books once per chat).

**Tech Stack:** Python 3.14, SQLAlchemy 2, Alembic, pytest (backend tests run in WSL: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest ...`).

**Spec:** GitHub issue #125 (`gh issue view 125`) + user decision 2026-12-18: option A (stored round marker column).

## Global Constraints

- The step stays DERIVED each turn (flow.py header); the marker is a fact, not a stored step.
- Code decides the tools per step; the AI never sees a Price or a time (AD-8, AR-13).
- Every Agent write goes through `run_action` and the agent write gate (`_lock_agent_chat`, FR-21).
- No personal data in logs or traces (AD-13): the tool logs its name and outcome only.
- A changed prompt is a NEW file (`reply.v7.md`); old files stay (AR-17).
- Every bug fix adds a regression test (CLAUDE.md).
- Compare the marker with `Booking.created_at` using the DATABASE clock (`func.now()`), never the business clock: tests freeze the business clock (`fixed_clock`), while `created_at` is a server default.

## Review Focus

1. Customer asks for a new job while a Request is still open (`requested`): the tool is NOT offered; the Agent still says the team will confirm. → Task 3 test `test_open_request_offers_no_new_booking`.
2. Second booking for the SAME Service as the first: the old (used) quote must not come back; a fresh quote is made. → Task 4 test `test_new_round_same_service_gets_a_fresh_quote`.
3. Chat Page reload after a new round: the poll snapshot shows no old Booking card. → Task 2 test `test_poll_snapshot_hides_booking_from_old_round`.
4. A person takes the chat while the tool runs: nothing is cleared, the turn ends with no reply. → Task 1 test `test_start_new_booking_refuses_a_taken_chat`.
5. The tool called twice (a retry): harmless, same result. → Task 1 test `test_start_new_booking_twice_is_harmless`.

---

### Task 1: Round marker column + `agent_chat.start_new_booking` (CORE)

**Files:**
- Create: `backend/migrations/versions/0016_conversation_booking_round.py` (revision `"0016"`, down `"0015"`; add nullable `sa.DateTime(timezone=True)` column `booking_round_started_at` on `conversations`; downgrade drops it; header comment in 0013's style)
- Modify: `backend/app/modules/inbox/models.py` (`Conversation`: `booking_round_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))`, with a 2-line comment)
- Modify: `backend/app/modules/inbox/agent_chat.py` (`ChatDetails` gets `round_started_at: datetime | None`; `booking_details` fills it; new `start_new_booking`)
- Test: `backend/tests/integration/test_new_booking_round.py` (new)

**Interfaces:**
- Produces: `agent_chat.start_new_booking(session: Session, conversation_id: uuid.UUID) -> BookingDetailsStatus` — locks with `_lock_agent_chat` (raises `ChatTaken`), sets `problem = None`, `service_id = None`, `booking_round_started_at = func.now()`, calls `mark_conversation_changed`, flushes, returns `BookingDetailsStatus(saved=[], errors={}, missing=booking_details(session, conversation_id).missing)`.
- Produces: `ChatDetails.round_started_at: datetime | None = None` (default: `test_booking_details.py:321` builds `ChatDetails` without it).

- [ ] **Step 1: Write the failing tests** (reuse `make_shop`, `new_chat`, `fixed_clock` from `booking_helpers` / `test_inbox_list`, as `test_agent_tools.py` does)
  - `test_start_new_booking_clears_job_keeps_person`: chat with name, phone, address, problem, service saved → after the call: `problem is None`, `service_id is None`, name/address/phone unchanged, `booking_round_started_at is not None`, returned `missing == ["problem", "service_id"]`.
  - `test_booking_details_reads_round_start`: `booking_details(...).round_started_at` is None before, not None after.
  - `test_start_new_booking_refuses_a_taken_chat`: chat state `handoff` → `pytest.raises(ChatTaken)`; problem still saved.
  - `test_start_new_booking_twice_is_harmless`: two calls (separate transactions) → same `missing`, no error.
- [ ] **Step 2: Run, expect FAIL** (`ImportError` / no attribute `start_new_booking`).
- [ ] **Step 3: Write migration, model column, `ChatDetails` field, `start_new_booking`.**
- [ ] **Step 4: Run, expect PASS.** Also run `uv run alembic upgrade head` via the test DB fixture (the integration conftest migrates); `tests/integration/test_*versions*.py` and any migration test must stay green.
- [ ] **Step 5: Commit** `feat(inbox): booking round marker and start_new_booking (#125)`.
- [ ] **CHECKPOINT** (CORE): stop and explain to the user.

### Task 2: Bookings and quotes before the round no longer count (CORE)

**Files:**
- Modify: `backend/app/modules/bookings/repository.py:173` `newest_for_chat(self, conversation_id, since: datetime | None = None)` — when `since` is set, add `Booking.created_at > since`.
- Modify: `backend/app/modules/bookings/repository.py:201` `newest_open(self, conversation_id, service_id, now, since: datetime | None = None)` — when `since` is set, add `PriceQuote.created_at > since`.
- Modify: `backend/app/modules/bookings/service.py` — `chat_booking(session, conversation_id, since=None)`, `current_quote(session, conversation_id, service_id, since=None)`, `quote_price(session, conversation_id, service_id, since=None)`: each passes `since` through; docstrings say why.
- Modify: `backend/app/modules/agent/context.py:126-130` — pass `details.round_started_at` to `chat_booking` and `current_quote`.
- Modify: `backend/app/modules/agent/settle.py` `_accept` and `_make_quote` — read `agent_chat.booking_details(session, conversation_id)` (as `_make_quote` already does) and pass its `round_started_at` to `current_quote` / `quote_price`.
- Modify: `backend/app/modules/inbox/poll.py:101` — pass `conversation.booking_round_started_at` (the row was refreshed just above).
- Test: `backend/tests/integration/test_new_booking_round.py`

**Interfaces:**
- Consumes: `ChatDetails.round_started_at`, `Conversation.booking_round_started_at` (Task 1).
- Produces: the `since` parameters above; `read_flow` returns `booking_state=None` and `quote=None` for a chat whose Booking / quotes are older than the marker.

**Test set-up (plan review gap 5):** `booking_helpers.book()` sets no `conversation_id`/`quote_id`, so do NOT use it. Make the chat's Request with `at_slot` + `tap` (`tests/integration/test_agent_slots.py:45-62`), then close it with `bookings_service.confirm_request(session, owner_actor(biz), booking_id, None)` or `decline_request(...)` (`bookings/service.py:670`, `:706`). Put shared set-up in a helper inside `test_new_booking_round.py`.

- [ ] **Step 1: Failing tests**
  - `test_old_round_booking_is_ignored`: confirmed Booking → `read_flow(...).step == "sent"`; after `start_new_booking` → `read_flow(...).booking_state is None` and `.step == "collect"`.
  - `test_booking_after_round_start_counts`: `chat_booking(session, chat, since=<a time before the Booking>)` returns it; `since=None` returns it.
  - `test_poll_snapshot_hides_booking_from_old_round`: after the new round, the chat poll's `snapshot.booking is None` (use the poll helper `test_chat_poll.py` uses).
  - `test_old_round_accepted_quote_is_ignored` (regression, gap 3): accept a quote for Service X, do not book it, start a new round → `current_quote(session, chat, X, since=marker) is None`; `quote_price(..., since=marker)` returns a NEW quote (different id, not accepted).
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement the changes.**
- [ ] **Step 4: Run new tests + `test_chat_poll.py`, `test_agent_slots.py`, `test_agent_price.py`, `test_booking_requests.py`: PASS.**
- [ ] **Step 5: Commit** `fix(bookings): a new round hides the old Booking and quotes (#125)`.
- [ ] **CHECKPOINT** (CORE).

### Task 3: The flow offers `start_new_booking` after a closed Booking (CORE)

**Files:**
- Modify: `backend/app/modules/agent/flow.py` (header comment: one line on rounds; `_NEW_ROUND_STATES`; `allowed_tools`; `new_round`)
- Test: `backend/tests/unit/test_agent_flow.py`

**Interfaces:**
- Produces: `_NEW_ROUND_STATES: frozenset[BookingState] = frozenset({"confirmed", "completed", "declined", "expired", "cancelled"})`.
- Produces: `BookingFlow.allowed_tools` = `ALLOWED_TOOLS[self.step]`, plus `"start_new_booking"` when `self.booking_state in _NEW_ROUND_STATES`. `ALLOWED_TOOLS` itself is unchanged.
- Produces: `BookingFlow.new_round(self, missing: list[str]) -> BookingFlow` = `replace(self, missing=tuple(missing), quote=None, booking_state=None, slot_times=())`.
- Produces (gap 2): `prompt_blanks()` gets a new key `"new_booking"`: `"allowed"` when `"start_new_booking" in self.allowed_tools`; `"not yet"` when `self.booking_state == "requested"`; else `"not needed"`.

- [ ] **Step 1: Failing tests**
  - `test_prompt_blank_new_booking`: declined flow → `"allowed"`; requested → `"not yet"`; no booking → `"not needed"`.
  - `test_closed_booking_offers_new_booking` (parametrize the 5 states): `"start_new_booking" in flow(...).with_booking(state).allowed_tools`.
  - `test_open_request_offers_no_new_booking`: `requested` → not in `allowed_tools`; no booking → not in.
  - `test_new_round_goes_back_to_collect`: confirmed `sent` flow → `.new_round(["problem", "service_id"])` → `step == "collect"`, chips are the Service chips, `booking_state is None`.
- [ ] **Step 2: Run, expect FAIL.** **Step 3: Implement.** **Step 4: Run `tests/unit/test_agent_flow.py`: PASS.**
- [ ] **Step 5: Commit** `feat(agent): flow offers a new booking after a closed one (#125)`.
- [ ] **CHECKPOINT** (CORE).

### Task 4: The tool and the turn (CORE)

**Files:**
- Modify: `backend/app/modules/agent/tools.py` (header: three tools; new `ToolSpec`; `ToolOutcome.new_round: bool = False`; `run_tool` dispatch; `_start_new_booking`)
- Modify: `backend/app/modules/agent/turn.py` (after `run_tool`: `flow.new_round(outcome.missing)` when `outcome.new_round`, else `flow.after_save(outcome.missing)`; then `settle_tap` as now)
- Test: `backend/tests/integration/test_agent_tools.py`, `backend/tests/integration/test_new_booking_round.py`

**Interfaces:**
- Consumes: `agent_chat.start_new_booking` (Task 1), `BookingFlow.new_round` (Task 3).
- Produces: `ToolSpec(name="start_new_booking", description="Start a new booking in this chat when the Customer asks for another job after the last booking was confirmed, declined or expired. Their name, phone and address stay saved.", parameters={"type": "object", "properties": {}, "additionalProperties": False})`, placed between the two existing tools in `TOOLS`.
- `run_tool`: unknown names → "unknown tool"; known but not in `allowed` → "tool not allowed now"; `start_new_booking` → `run_action(lambda s: agent_chat.start_new_booking(s, conversation_id))` → `ToolOutcome(ToolStep(call, status.model_dump_json()), missing=status.missing, new_round=True)`.

- [ ] **Step 1: Failing tests**
  - Update `test_two_tools_are_defined` → `test_three_tools_are_defined`: `["save_booking_details", "start_new_booking", "hand_off"]`; `test_tools_for_steps` unchanged results.
  - `test_start_new_booking_not_allowed_at_collect`: `run(..., "start_new_booking")` with `COLLECT` → `is_error`, result `{"error": "tool not allowed now"}`, problem still saved.
  - `test_turn_starts_a_second_booking` (FakeAI `script=[ToolCall("c1", "start_new_booking", {})]`, chat with a confirmed Booking; `TurnRecord` is built in `reply.py:140`, so run the turn through `chat.answer(...)` as `test_agent_reply.py` does and read `turn_lines(caplog)`): the line has `tool=start_new_booking`, `step_before=sent`, `step_after=collect`; the saved Agent reply carries Service chips; no handoff.
  - `test_declined_chat_at_price_offers_new_booking`: declined Booking → step is `price` (settle makes a new quote) and `start_new_booking` is offered (`ai.offered` includes it).
  - `test_new_round_same_service_gets_a_fresh_quote`: after the new round, save problem + the SAME Service → `read_flow(...).step == "price"` with a quote whose id differs from the first Booking's `quote_id`.
- [ ] **Step 2: Run, expect FAIL.** **Step 3: Implement.** **Step 4: Run all `tests/integration/test_agent_*.py` + `test_new_booking_round.py`: PASS.**
- [ ] **Step 5: Commit** `fix(agent): a second booking in the same chat starts a new flow (#125)`.
- [ ] **CHECKPOINT** (CORE).

### Task 5: Prompt v7 (STANDARD)

**Files:**
- Create: `backend/app/modules/agent/prompts/reply.v7.md` = copy of v6, plus (gaps 1, 2) — NOT inside one step's section, so it holds at every step (incl. `price` after a declined/expired Booking):
  - Under "Free times: {free_times}": `New booking: {new_booking}`.
  - A new paragraph before "Questions you cannot answer": `Another job: if the Customer asks for a different or another job, and New booking is allowed, call start_new_booking. If New booking is not yet, say that the team will reply to the open request first, and that they can ask for the next job after that. Do not hand off for a new job.`
  - In `out_of_scope`: "asks for something other than booking a visit" stays (a new job IS booking a visit).
- Modify: `backend/app/modules/agent/prompts.py` → `_load("reply.v7")`, comment line `v7 (#125): start_new_booking after a closed Booking.`
- Modify: `evals/README.md` lines naming `reply.v6` (≈122, 168, 205) → `reply.v7` (gap 8).
- Test: `backend/tests/unit/test_agent_prompts.py` → `test_reply_prompt_is_v7`; assert `"start_new_booking" in REPLY_PROMPT.template` and `"{new_booking}" in REPLY_PROMPT.template`. Check any test that renders all blanks (e.g. "no blank left unfilled") still passes.

- [ ] Steps: failing test → implement → full backend suite (`uv run pytest`) + the CI `lint` job's commands → commit `feat(agent): reply prompt v7 offers a new booking (#125)`.
- Evals: the CI eval gate runs on OpenAI with the new prompt; no new eval case (eval world has no pre-made Booking, so the tool is never offered there). If the gate's scores move, re-save `evals/golden_baseline.json` / `golden_smoke_baseline.json` in the same PR (gap 8).

### Finish

- Opus whole-branch review → fix findings → mattpocock code-review → PR "Fixes #125" → after-story Understanding Gate (`docs/agents/after-story.md`).
