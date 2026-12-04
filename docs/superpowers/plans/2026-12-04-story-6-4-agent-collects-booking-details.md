# Story 6.4 — The Agent collects booking details — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task (CLAUDE.md: native build, checkpoint after each CORE task, one Opus whole-branch review at the end). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Agent uses tools to read Services and Working Hours, saves name, phone, address, problem, and Service for the chat, asks only for what is missing, and shows Service chips.

**Architecture:** The AI port gets tool types (`ToolSpec`, `ToolCall`, `ToolStep`); each adapter translates them for its provider. A new `agent/turn.py` runs the tool loop (max 4 tool calls; the last call has tools off). Every AI call in the loop goes through `metered_reply` (time, cap, trace). Tool handlers in `agent/tools.py` call only front doors (`business`, `inbox`), one short transaction per tool call. `inbox` stores the details: phone on the Customer; name, address, problem, and Service on the Conversation (the name also fills an empty Customer name). A phone that another Customer already has moves a fresh chat to that Customer (decision 2026-12-04, option A); `bookings` moves its rows under the capacity lock.

**Tech Stack:** FastAPI, SQLAlchemy 2, Alembic, Postgres 18, Valkey, SAQ, anthropic + openai SDKs, Langfuse, Next.js + vitest.

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 6.4: The Agent collects booking details"; architecture `ARCHITECTURE-SPINE.md` AD-7, AD-8, AD-13, AD-15, AD-16.

**Plan review:** an Opus critique (2026-12-04) found 15 gaps; all are fixed below (marked "R1"…"R15" where they land).

## Global Constraints

- Tools: "reads Services and Working Hours only through tools whose handlers call other modules' front doors, one tool call at a time" (AR-13). One tool call per AI answer: Claude `disable_parallel_tool_use: True`, Chat Completions `parallel_tool_calls: False`. If a provider still returns several calls, use the first one only and replay only that one (R8).
- "each tool schema is defined once in `agent`, and the AI port translates it per provider" (AR-13).
- "at most 4 tool calls" per agent turn (AR-12).
- Collect "name, phone, address, problem description, and the matching Service … asks only for the details still missing" (FR-16).
- Phone: "a valid Indian mobile number; if not, the Agent asks again" — reuse `inbox.schemas.normalize_phone` (stored as "+91" + 10 digits). Devanagari digits ०-९ are changed to 0-9 first (R11).
- "`inbox` links the Customer by `(business_id, phone)` for the Owner's view only; the visitor never sees other chats by that phone" (AR-10). The visitor and the model must not learn whether a phone is already known: a known phone and a new phone give the same tool result and the same `missing` list (R3).
- A chat can set a phone only ONCE: only while its Customer has no phone. A chat never changes or merges a Customer that already has a phone (R1).
- Service chips: "real buttons; chips show on the last Agent Message only, and typing also works" (UX-DR9). Tap a Service chip = send its label as a normal Customer Message.
- Daily cap decision (NFR-7): **every AI call counts, tool rounds included**. One turn = at most 5 AI calls (4 tool calls + 1 final answer). No new code: `metered_reply` already counts each call (R14 numbers go into the NFR-7 note).
- No Price in any tool result (AD-8: Prices reach the Customer only as server chips, Story 6.5). No times or dates in reply text (reply.v1 rule, Story 6.7 post-check): the Working Hours tool says only open/closed per day (R5).
- No PII in logs or Tempo spans (AD-13). Tool arguments stay a dict in the Langfuse input, so `core.masking.mask` hides keys named like `phone` and `address`. The name stays unmasked in Langfuse (NFR-8 allows it). Logs carry the tool name and ok/error only.
- AR-4: no transaction open during an AI call; each tool call is its own short transaction, with `SET LOCAL lock_timeout = '2s'` (R4); tools are idempotent.
- Write tools act only while the Conversation state is `agent` (FR-21, R10).
- Lock order for the phone move (same as Customer delete): capacity lock → Customer row → visitor token rows → Conversation rows.
- All tenant-table writes use the base repository's `update_where` / `delete_where`, so the `business_id` filter stays (R9).
- No version bump for detail saves or moves: no screen shows the details yet (R12).
- Backend tests run in WSL: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest …`. Frontend tests run in PowerShell: `npm test -- …` in `frontend/`.

## Review Focus

1. A visitor tries to change or merge a known Customer by typing a second phone → refused, nothing changes (Task 6 tests `test_second_phone_never_overwrites_known_customer`, `test_second_phone_never_merges_two_customers`).
2. A known phone vs a new phone → same tool result and same `missing` (Task 6 `test_known_and_new_phone_look_the_same`).
3. A wrong phone, then a right one (also in Devanagari digits) → first refused with "ask again", second saves (Task 5 `test_invalid_phone_is_refused_then_valid_one_saves`, `test_devanagari_digits_are_accepted`).
4. The model wants a 5th tool call, or time is short → the last call has tools off; a model that still calls a tool → FR-22 fallback (Task 8 `test_fifth_call_has_tools_off`, `test_low_time_forces_final_call_without_tools`, `test_tool_call_when_tools_off_falls_back`).
5. A tool hits a database error or a lock wait → FR-22 fallback at once, not after 25 s (Task 8 `test_tool_database_error_falls_back`).

---

### Task 1 (CORE): Tool types in the AI port, and FakeAI that can call tools

**Files:**
- Modify: `backend/app/modules/agent/ai.py`, `backend/app/modules/agent/adapters/fake.py`, `backend/app/modules/agent/llm_trace.py` (blank-text check only)
- Test: `backend/tests/unit/test_agent_ai.py`

**Interfaces:**
- Produces (in `ai.py`):
  - `@dataclass(frozen=True) class ToolSpec: name: str; description: str; parameters: dict[str, Any]` (a JSON Schema object)
  - `@dataclass(frozen=True) class ToolCall: call_id: str; name: str; arguments: dict[str, Any]; replay: Any = field(default=None, compare=False, repr=False)` — `replay` is the adapter's own copy of the assistant turn (Claude: its content blocks, thinking included). Only the adapter that made it reads it (R2).
  - `@dataclass(frozen=True) class ToolStep: call: ToolCall; result: str; is_error: bool = False`
  - `AIReply` gets a 4th field `tool_call: ToolCall | None = None`. Rule: either `tool_call` is set (text may be ""), or text is non-blank.
  - `AIModel.reply(self, system: str, turns: list[Turn], timeout_seconds: float, tools: Sequence[ToolSpec] = (), steps: Sequence[ToolStep] = (), may_call_tools: bool = True) -> AIReply`. Docstring: a tool call when `may_call_tools` is False raises `AIFailed("tool call not allowed")`. `steps` = this turn's earlier tool calls and results, in order; non-empty `steps` need non-empty `tools`.
  - `FakeAI(delay_seconds=0.0, on_reply=None, script: Sequence[ToolCall] = ())`: while `may_call_tools` and `len(steps) < len(script)`, returns `AIReply("", in_words, 0, tool_call=script[len(steps)])`; otherwise the existing "Fake reply: …" text.
- `traced_reply`: blank-text check becomes `result.tool_call is None and not result.text.strip()`.

- [ ] **Step 1: Failing tests:** `test_fake_ai_follows_its_script_then_answers` (first call → `tool_call.name == "list_services"`, `text == ""`; with one step → "Fake reply:" text); `test_fake_ai_never_calls_a_tool_when_not_allowed`.
- [ ] **Step 2: Run** `uv run pytest tests/unit/test_agent_ai.py -q` → FAIL (`ToolCall` not defined).
- [ ] **Step 3: Implement.** Add `**_` to every test stub `def reply(self, system, turns, timeout_seconds)` (`tests/integration/test_agent_cap.py`, `test_agent_reply.py` ×3, `tests/unit/test_agent_llm_trace.py`, `test_agent_metered.py`; confirm with `grep -rn "def reply" tests`).
- [ ] **Step 4: Run** `uv run pytest tests/unit -q` → PASS.
- [ ] **Step 5: Commit** `feat(agent): tool types in the AI port; FakeAI can follow a tool script`.

**Checkpoint (CORE).**

### Task 2 (CORE): The Claude adapter translates tools

**Files:** Modify `backend/app/modules/agent/adapters/claude.py`; Test `backend/tests/unit/test_agent_ai.py`.

**Interfaces:** Consumes Task 1 types. Translation:
- `tools` → `[{"name", "description", "input_schema": parameters}]`; sent only when `tools` is not empty, with `tool_choice={"type": "auto", "disable_parallel_tool_use": True}`, or `{"type": "none"}` when `may_call_tools` is False.
- Each step → `{"role": "assistant", "content": call.replay}` (the original blocks, thinking included, R2) then `{"role": "user", "content": [{"type": "tool_result", "tool_use_id", "content": result, "is_error": is_error}]}`, after `as_chat_messages(turns)`.
- A tool call = the FIRST `tool_use` block in `response.content`, whatever the `stop_reason` (R8). It is checked BEFORE the blank-text check. `replay` = `[block.model_dump(exclude_none=True) for block in response.content]`, keeping only the blocks up to and including that first `tool_use`.
- A tool call while `may_call_tools` is False → `AIFailed("tool call not allowed", *tokens)`.

- [ ] **Step 1: Failing tests:** `test_claude_sends_tools_once_and_one_at_a_time`; `test_claude_replays_the_original_blocks_and_the_tool_result` (a thinking block in the stub response comes back unchanged; `is_error` sent); `test_claude_returns_the_first_tool_call`; `test_claude_tools_off_sets_tool_choice_none`; `test_claude_without_tools_sends_no_tool_fields`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** Check the current Anthropic tool-use docs (thinking + tool_use replay rule) before coding; a short note in the file says which rule the replay follows.
- [ ] **Step 4: Run** `uv run pytest tests/unit/test_agent_ai.py -q` → PASS.
- [ ] **Step 5: Commit** `feat(agent): Claude adapter speaks tools`.

### Task 3 (CORE): The Chat Completions adapter (OpenAI, Groq) translates tools

**Files:** Modify `backend/app/modules/agent/adapters/chat_completions.py`, `openai_api.py`, `groq.py` (pass the new arguments through); Test `backend/tests/unit/test_agent_ai.py`.

**Interfaces:** `chat_completion_reply(client, model_id, system, turns, timeout_seconds, reasoning_effort=None, tools=(), steps=(), may_call_tools=True) -> AIReply`. Translation:
- `tools` → `[{"type": "function", "function": {"name", "description", "parameters"}}]`, with `parallel_tool_calls=False` and `tool_choice="auto"` (or `"none"` when not allowed). Nothing tool-related is sent when `tools` is empty.
- Each step → `{"role": "assistant", "content": None, "tool_calls": [{"id", "type": "function", "function": {"name", "arguments": json.dumps(arguments)}}]}` then `{"role": "tool", "tool_call_id": id, "content": result}`.
- A tool call = `choice.message.tool_calls[0]` when that list is not empty, whatever the `finish_reason` (R8); checked BEFORE the blank-text check. `json.loads(arguments)` not JSON or not a dict → `AIFailed("bad tool arguments", *tokens)`.
- OpenAI keeps `reasoning_effort="none"` (gpt-6-luna needs it for tool calls on Chat Completions). Groq gets `parallel_tool_calls` too; Task 8 Step 6 checks it live in local dev (if Groq refuses it, send it from `openai_api.py` only).

- [ ] **Step 1: Failing tests:** `test_chat_completions_sends_function_tools_one_at_a_time`; `test_chat_completions_sends_steps_as_tool_messages`; `test_chat_completions_returns_the_first_tool_call` (two calls in the stub → the first); `test_chat_completions_bad_tool_arguments_fail`; `test_openai_tool_call_keeps_reasoning_effort_none`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest tests/unit/test_agent_ai.py -q` → PASS.
- [ ] **Step 5: Commit** `feat(agent): OpenAI and Groq adapters speak tools`.

**Checkpoint (CORE).**

### Task 4 (STANDARD): Metered and traced calls carry tools; Langfuse masks tool arguments

**Files:** Modify `backend/app/modules/agent/metered.py`, `backend/app/modules/agent/llm_trace.py`, `backend/app/core/masking.py` (comment: Story 6.4 done — tool arguments are dicts, so keys like address/phone are hidden; a name stays visible, NFR-8 allows it); Test `backend/tests/unit/test_agent_metered.py`, `backend/tests/unit/test_agent_llm_trace.py`.

**Interfaces:**
- `metered_reply(ai, business_id, prompt_version, system, turns, turn_deadline, langfuse=None, *, tools=(), steps=(), may_call_tools=True) -> AIReply` — passes the three through.
- `traced_reply(ai, prompt_version, system, turns, timeout_seconds, langfuse=None, *, tools=(), steps=(), may_call_tools=True)`. Langfuse input adds `"steps": [{"tool": name, "arguments": arguments_dict, "result": result}]` (never `replay`); output is the text, or `{"tool_call": name, "arguments": arguments_dict}`. The log line adds `"tool_call": name or None`.

- [ ] **Step 1: Failing tests:** `test_metered_reply_passes_tools_and_steps`; `test_tool_arguments_named_address_and_phone_are_masked` (args `{"address": "Flat 4, MG Road", "phone": "9876543210", "problem": "AC leaks"}` → no "MG Road", no "9876543210", has "AC leaks"); `test_tool_call_output_is_recorded`.
- [ ] **Step 2: Run** `uv run pytest tests/unit/test_agent_metered.py tests/unit/test_agent_llm_trace.py -q` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** same → PASS.
- [ ] **Step 5: Commit** `feat(agent): metered calls carry tools; tool arguments masked in Langfuse`.

### Task 5 (CORE): inbox stores booking details and says what is missing

**Files:**
- Create: `backend/migrations/versions/0013_conversation_booking_details.py` — adds to `conversations`: `name text NULL`, `address text NULL`, `problem text NULL`, `service_id uuid NULL`, composite FK `(business_id, service_id) → services(business_id, id)`.
- Modify: `backend/app/modules/inbox/models.py`, `backend/app/modules/inbox/schemas.py`, `backend/app/modules/inbox/service.py`
- Test: `backend/tests/integration/test_booking_details.py` (new)

**Interfaces:**
- `inbox.schemas`:
  - `DETAIL_FIELDS = ("name", "phone", "address", "problem", "service_id")` — ONE name per field in `saved`, `errors`, `missing`, and the tool arguments (R11).
  - `MAX_DETAIL = 500`.
  - `class BookingDetailsIn(BaseModel)`, `model_config = ConfigDict(extra="forbid")`: the five fields, all `str | None = None` (raw; the service checks each one alone).
  - `class BookingDetailsStatus(BaseModel): saved: list[str]; errors: dict[str, str]; missing: list[str]`.
  - Extract `clean_name(value: str) -> str` from `PhoneBookingIn.clean_name`; use it in both places.
  - `normalize_phone` first changes Devanagari digits ०-९ to 0-9 (`str.maketrans`); the comment explains why (R11).
- `inbox.service`:
  - `missing_booking_details(session, conversation_id) -> list[str]` — in `DETAIL_FIELDS` order. `name`, `address`, `problem` from the Conversation; `phone` from the Customer; `service_id` missing when None OR the Service is no longer active (R11). The Customer's stored name never counts (R3).
  - `save_booking_details(session, conversation_id, details: BookingDetailsIn) -> BookingDetailsStatus`:
    - Locks the Conversation row; state not `agent` → `errors == {"stop": "A person has this chat now. Do not save."}`, nothing saved (R10). Conversation gone → same "stop" error (R9).
    - `None` or blank string = not given: no save, no error (R11).
    - Name: `clean_name`; saved on the Conversation always (a typo fix works); also on the Customer when the Customer has no phone yet or no name.
    - Address/problem: strip, ≤ `MAX_DETAIL`, no control characters except newline.
    - `service_id`: a UUID of an active Service (`business_service.get_active_service`; NotFound → error).
    - Phone: this task saves it only when the Customer has no phone and no other Customer has it (Task 6 adds the rest).
    - Error texts: phone `"Not a valid Indian mobile number. Ask the Customer again."`; service `"Not one of this Business's Services. Call list_services."`; others `"Too long or has characters we cannot save. Ask again."`.

- [ ] **Step 1: Failing tests** (one line each says the behaviour):
  - `test_new_chat_misses_all_five_details` → `["name","phone","address","problem","service_id"]`.
  - `test_saved_details_are_no_longer_missing`.
  - `test_invalid_phone_is_refused_then_valid_one_saves` → `"98765 43210"` saves as `"+919876543210"`.
  - `test_devanagari_digits_are_accepted` → `"९८७६५४३२१०"` saves as `"+919876543210"`.
  - `test_blank_or_null_field_is_not_given` → no error, not saved.
  - `test_bad_field_does_not_block_good_fields`.
  - `test_inactive_or_foreign_service_is_refused`; `test_deactivated_service_is_missing_again`.
  - `test_name_can_be_corrected_in_the_same_chat`.
  - `test_no_save_after_handoff` → state `handoff` → "stop" error, nothing saved.
  - `test_saving_twice_is_idempotent`.
- [ ] **Step 2: Run** `uv run pytest tests/integration/test_booking_details.py -q` → FAIL.
- [ ] **Step 3: Implement** migration, model, schemas, service.
- [ ] **Step 4: Run** the new file plus `tests/integration/test_migrations.py tests/integration/test_inbox_tables.py tests/integration/test_phone_booking.py` → PASS.
- [ ] **Step 5: Commit** `feat(inbox): store booking details per chat and report what is missing`.

**Checkpoint (CORE).**

### Task 6 (CORE): A known phone moves a fresh chat to that Customer (option A)

**Files:**
- Modify: `backend/app/modules/bookings/service.py`, `repository.py`, `schemas.py`
- Modify: `backend/app/modules/inbox/service.py`, `backend/app/modules/inbox/repository.py`
- Modify: `backend/tests/unit/test_capacity_writer_guard.py`
- Test: `backend/tests/integration/test_booking_details.py`, `backend/tests/integration/test_phone_link_lock_order.py` (new, in the style of `test_phone_booking_lock_order.py`)

**Interfaces:**
- `bookings.service._locked_repository(session) -> BookingRepository` — the only caller of `take_capacity_lock()`. `_capacity_writer` = `require_roles` then `_locked_repository`.
- Guard test (R9): the lock call sits only in `_locked_repository`, AND `_locked_repository` is called only from `_capacity_writer` and `link_customer_phone`.
- `bookings.schemas.CustomerMove(BaseModel): from_customer_id: uuid.UUID; to_customer_id: uuid.UUID`.
- `bookings.service.link_customer_phone(session, link: Callable[[], CustomerMove | None]) -> None` — for the Agent only (no User, so no Role check; the tenant comes from the job payload; the docstring says so). Takes the capacity lock, runs `link()`, then on a move `BookingRepository.move_customer(from_id, to_id) -> int` (`update_where`). No commit.
- `ConversationRepository.move_to_customer(from_customer_id, to_customer_id) -> int` (`update_where`).
- In `inbox.save_booking_details`, a valid phone runs FIRST, through `bookings_service.link_customer_phone(session, link)`. `link()`:
  1. locks the chat's Customer C (`CustomerRepository.lock`); None → "stop" error (deleted mid-turn);
  2. `C.phone` already set: same phone → saved (idempotent); other phone → error `"A phone is already saved for this chat. The team can change it."`, nothing changes (R1);
  3. `X = find_by_phone(phone)`; None → `C.phone = phone`, return None;
  4. else: lock C's visitor tokens, then C's Conversations (same calls as `delete_customer`); `move_to_customer(C, X)`; `X.name = X.name or C.name`; return `CustomerMove(C, X)`.
  After a move: delete C (`delete_where(Customer.id == C)`). The tool result is `saved: ["phone"]` in both cases 3 and 4 (R3).

- [ ] **Step 1: Failing tests:**
  - `test_known_phone_moves_chat_to_existing_customer` → Conversation.customer_id == X; C gone.
  - `test_known_and_new_phone_look_the_same` → same `BookingDetailsStatus`; `missing` still has `name` when only the phone was given (R3).
  - `test_move_carries_bookings_and_deletes_empty_customer` → a Booking made for C by `create_conversation_booking` now has customer_id X.
  - `test_second_phone_never_overwrites_known_customer` → after a move, a second phone → error; X keeps its phone.
  - `test_second_phone_never_merges_two_customers` → X and Y both stay; X's other chats stay with X.
  - `test_same_phone_from_two_browsers_links_but_each_visitor_sees_own_chat` → Owner `customer_details` counts 2 Conversations; each visitor's GET messages shows only its own bodies.
  - `test_owner_delete_after_move_deletes_both_chats`.
  - `test_phone_link_races_send_and_delete` (threads): a link racing a Customer send on the same chat, and an Owner `delete_customer(X)` → no deadlock, no foreign-key error, a consistent end state.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest tests/integration/test_booking_details.py tests/integration/test_phone_link_lock_order.py tests/integration/test_inbox_delete_customer.py tests/integration/test_phone_booking.py tests/unit/test_capacity_writer_guard.py -q` → PASS.
- [ ] **Step 5: Commit** `feat(inbox): a known phone links a fresh chat to its Customer (Owner view only)`.

**Checkpoint (CORE).**

### Task 7 (CORE): The tool definitions and their handlers

**Files:** Create `backend/app/modules/agent/tools.py`; Test `backend/tests/integration/test_agent_tools.py`.

**Interfaces:**
- `TOOLS: tuple[ToolSpec, ...]` — defined once here:
  - `list_services` (no arguments) → JSON `[{"service_id", "name", "duration_minutes"}]` from `business_service.list_active_services`. No price.
  - `get_working_hours` (no arguments) → JSON `[{"weekday": "Sat", "open": true | false}]` for the next 7 days from today in the Business timezone (`business_service.business_clock` + `open_hours`). No times, no dates (R5).
  - `save_booking_details` (`name`, `phone`, `address`, `problem`, `service_id`: optional strings; `additionalProperties: false`) → JSON of `BookingDetailsStatus`.
  - `show_service_choices` (no arguments) → sets the reply's chips; result `"The Service buttons will show under your reply."`.
- `@dataclass class TurnState: actions: list[dict[str, str]]` (starts empty).
- `run_tool(conversation_id: uuid.UUID, call: ToolCall, state: TurnState) -> ToolStep` — the caller is inside `tenant_scope`. One `Session(get_engine())` + `session.begin()` per call, first statement `SET LOCAL lock_timeout = '2s'` (R4). Unknown name → `{"error": "unknown tool"}`, `is_error=True`; arguments that fail `BookingDetailsIn` (wrong types, extra keys) → `{"error": "bad arguments"}`, `is_error=True`; a status with errors → `is_error=False` (the model must read it). Database errors are NOT caught here (Task 8 handles them). Logs `"agent tool call"` with `extra={"tool": name, "outcome": "ok" | "error"}` only. Chip shape: `{"type": "service", "service_id": str(id), "label": name}`.

- [ ] **Step 1: Failing tests:** `test_list_services_has_no_price`; `test_working_hours_say_open_or_closed_only` (a closed day → `open: false`; no ":" digits in the JSON); `test_save_booking_details_tool_saves_and_reports_missing`; `test_show_service_choices_builds_chips_for_active_services`; `test_unknown_tool_returns_error`; `test_bad_arguments_return_error`; `test_tool_call_leaves_no_pii_in_logs_or_spans` (a `phone` and `address` argument appear in neither caplog nor the recorded spans; same style as `test_agent_trace_privacy.py`, R15).
- [ ] **Step 2: Run** `uv run pytest tests/integration/test_agent_tools.py -q` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(agent): tools for Services, Working Hours, booking details, Service chips`.

**Checkpoint (CORE).**

### Task 8 (CORE): The tool loop, prompt v2, and replies with chips

**Files:**
- Create: `backend/app/modules/agent/turn.py`; `backend/app/modules/agent/prompts/reply.v2.md`
- Modify: `backend/app/modules/agent/reply.py`, `prompts.py`, `metered.py` (`NoReplyReason` adds `"tool_failed"`), `backend/app/core/jobs.py` (the 22 s comment: the turn now has up to 4 tool transactions, each ≤ 2 s lock wait, all inside the 9 s turn), `backend/app/modules/inbox/service.py` (`save_agent_reply` gets `actions`; the `save_fallback_reply` docstring lists `tool_failed`)
- Test: `backend/tests/integration/test_agent_reply.py`, `backend/tests/unit/test_agent_prompts.py`

**Interfaces:**
- `turn.MAX_TOOL_CALLS = 4`; `turn.FINAL_RESERVE_SECONDS = 3.0` (read at call time, so tests can change it).
- `@dataclass(frozen=True) class TurnResult: text: str; actions: list[dict[str, str]]; steps: list[ToolStep]` — Story 6.7 regenerates from `steps` with tools off (R7).
- `turn.run_turn(ai, business_id, conversation_id, system, turns, turn_deadline) -> TurnResult` — loop: `may = len(steps) < MAX_TOOL_CALLS and turn_deadline - time.monotonic() > FINAL_RESERVE_SECONDS` (R4); `metered_reply(..., tools=TOOLS, steps=steps, may_call_tools=may)`; no tool call → `TurnResult(text.strip(), state.actions, steps)`; else `steps.append(run_tool(...))`. A `sqlalchemy.exc.SQLAlchemyError` from `run_tool` → `NoAIReply("tool_failed")` (R4). Other errors pass through like `metered_reply`'s.
- `Prompt.render(business_name: str, missing_details: Sequence[str] = ()) -> str` — replaces `{missing_details}` with `", ".join(...)` or `"none"` (R13). `REPLY_PROMPT = _load("reply.v2")`; `reply.v1.md` stays (old traces name it).
- `reply.v2.md` = v1 text plus: the five details; "Still missing: {missing_details}"; ask only for missing ones, the name before the phone (R3); call `save_booking_details` as soon as the Customer gives any; on an error for a field, ask for it again; a "stop" error → say a person will reply; call `list_services` to learn the Services, and `show_service_choices` when asking which Service; use `get_working_hours` only to know whether the Business is open on a day, and never state hours, days, or dates (R5); when nothing is missing, thank them and say the team will confirm soon; never offer times yet.
- `inbox.save_agent_reply(session, conversation_id, upto_seq, body, actions: list[dict[str, str]] | None = None)`.
- `_answer_locked`: transaction 1 also reads `missing_booking_details`; calls `run_turn`; transaction 2 saves text + actions.

- [ ] **Step 1: Failing tests** (`FakeAI(script=...)` drives the loop):
  - `test_agent_saves_details_through_a_tool`.
  - `test_service_question_carries_chips` → `actions[0]["type"] == "service"`.
  - `test_fifth_call_has_tools_off` → a 6-call script; the AI sees `may_call_tools` `[True]*4 + [False]`; exactly 5 AI calls; a reply is saved.
  - `test_low_time_forces_final_call_without_tools` → `FINAL_RESERVE_SECONDS` larger than the turn → first call has tools off.
  - `test_tool_call_when_tools_off_falls_back` → FR-22 text, Handoff.
  - `test_tool_database_error_falls_back` → `run_tool` raises `OperationalError` → FR-22 text at once.
  - `test_each_ai_call_in_the_loop_counts_against_the_cap`.
  - `test_prompt_lists_missing_details` (unit): `["phone"]` → `"Still missing: phone"`; no argument → `"none"`.
- [ ] **Step 2: Run** `uv run pytest tests/integration/test_agent_reply.py tests/unit/test_agent_prompts.py -q` → FAIL.
- [ ] **Step 3: Implement.** `turn.py` calls `metered_reply` only (keeps `test_metered_reply_is_the_only_caller_of_the_cap_and_the_trace` green).
- [ ] **Step 4: Run** the full backend suite `uv run pytest -q`, then `uv run ruff check .` and `uv run lint-imports` → PASS.
- [ ] **Step 5: Commit** `feat(agent): tool loop with max 4 tool calls; replies carry Service chips`.
- [ ] **Step 6: Live smoke (local dev, fake data only):** one chat with Groq and one with OpenAI (`AI_PROVIDER` swap). Both reach "nothing missing" with chips shown. If Groq refuses `parallel_tool_calls`, apply the Task 3 fallback and commit.

**Checkpoint (CORE).**

### Task 9 (STANDARD): Service chips on the Chat Page

**Files:**
- Modify: `backend/app/modules/inbox/schemas.py` — `class ServiceChip(BaseModel): type: Literal["service"]; service_id: uuid.UUID; label: str`; `ChatAction = ServiceChip` with a comment: Story 6.5 turns it into `Annotated[ServiceChip | PriceChip, Field(discriminator="type")]` (a union picked by the `type` field) (R6); `MessageOut.actions: list[ChatAction]`.
- Regenerate: `frontend/openapi.json`, `frontend/src/api/schema.d.ts` (`uv run python -m app.export_openapi ../frontend/openapi.json`, then `npm run gen:api`).
- Create: `frontend/src/components/QuickReplies.tsx`; Modify `frontend/src/components/ChatPanel.tsx`, `frontend/src/components/Composer.tsx` (a way to focus the box from outside, e.g. a `ref` prop)
- Test: `frontend/src/components/ChatPanel.test.tsx`

**Interfaces:** `QuickReplies({ chips, onPick }: { chips: ChatAction[]; onPick: (chip: ChatAction) => void })` — a `role="group"` `aria-label="Quick replies"` row of `<button type="button">` with `PILL_BUTTON` (44 px), rendered OUTSIDE the `role="log"` list (R6). ChatPanel shows it only when: the LAST item is a saved `agent` Message with actions, `conversation_state === "agent"`, and the composer shows. `onPick`: `service` → `thread.send(chip.label)`, then focus the composer.

- [ ] **Step 1: Failing tests:** `shows Service chips under the last Agent Message`; `hides chips once the Customer writes again`; `hides chips after a Take over`; `chips on an older Agent Message are not shown`; `tapping a chip sends its label and focuses the composer`.
- [ ] **Step 2: Run** `npm test -- ChatPanel` → FAIL.
- [ ] **Step 3: Implement.** No new packages. Check the Inbox `ConversationView` still type-checks with the typed `actions`.
- [ ] **Step 4: Run** `npm test`, `npm run lint`, `npm run build` (bundle ≤ 200 KB) → PASS.
- [ ] **Step 5: Commit** `feat(chat): Service choice chips on the last Agent Message`.

### Task 10 (BOILERPLATE): Docs and status

**Files:** `_bmad-output/planning-artifacts/epics.md`, `_bmad-output/implementation-artifacts/sprint-status.yaml`.

- [ ] **Step 1:** NFR-7 note (R14): "Story 6.4 decision: every AI call counts, tool rounds included; a turn makes at most 5 AI calls. A typical reply uses 2–3, so the demo cap of 200 is about 70 replies a day. One visitor at the send limit (30 Messages / 10 min) can use up to 150 calls in 10 minutes." Notes for later stories (R12): 6.8 shows the collected name, phone, address, problem to the team; 6.6 copies the address onto the Booking Request. Set `6-4-…: done` on the story branch before merge.
- [ ] **Step 2:** Run evals smoke as CI does (`evals/README.md`) → PASS.
- [ ] **Step 3: Commit** `docs: Story 6.4 cap decision and notes; status done`.

Then: mattpocock code-review, one Opus whole-branch review, PR (closes the Story 6.4 GitHub issue), then `docs/agents/after-story.md`.
