# Story 6.11 — The Agent acts, then speaks — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (CLAUDE.md: native build, checkpoint after each CORE task). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One Agent turn reads all facts first (Transaction 1), derives the step in code, makes AI call 1 (may ask for ONE tool allowed for the step), runs it, then AI call 2 (tools off) writes the reply; code adds the Service chips.

**Architecture:** New pure `agent/steps.py` (step + allowed tools + chips) and `agent/context.py` (facts read through front doors in Transaction 1, and the system prompt). `agent/tools.py` shrinks to two tools (`save_booking_details`, `hand_off`). `agent/turn.py` becomes act → (tool) → speak. `agent/reply.py` wires it and writes one `agent turn finished` log line. No new tables, no port change.

**Tech Stack:** Python 3.14, FastAPI, SQLAlchemy 2, pytest + Testcontainers, Redis, import-linter.

**Spec:** GitHub issue #92; `_bmad-output/planning-artifacts/sprint-change-proposal-2026-12-06.md` (S2); `docs/agent-architecture-v2.md` (Layers 1–3, "One turn, step by step").

## Global Constraints

- At most 1 tool call and at most 3 AI calls per turn (this story makes at most 2; Story 6.7 adds the rewrite call).
- Tools per step: `collect` → `save_booking_details`, `hand_off`; `price`, `slot`, `sent` → `hand_off`.
- The step is derived from saved data, never stored. No migration.
- Facts through front doors only: `inbox.service`, `business.service`. `agent` must not import `app.modules.bookings.slots` (import-linter).
- Services in the prompt: id and name only. Never a Price. Open days: weekday + open/closed. Never times or dates.
- History: last 30 Messages (`inbox.service.HISTORY_LIMIT`), and at most `HISTORY_CHAR_LIMIT = 8000` characters; the newest Message is always kept.
- Field error = normal result. Wrong call (unknown tool, not allowed now, bad arguments) = `is_error=True`.
- Logs: names, numbers, and reason words only. Never Message text, tool arguments, or personal data (AD-13).
- New prompt file `prompts/reply.v3.md`. `reply.v1.md` and `reply.v2.md` stay (old traces name them).
- Backend tests run in WSL: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest <path> -q`.

## Review Focus

1. A Business with no active Services, step `collect`: no chips; the prompt says there are no Services to pick. → Task 4 `test_no_services_means_no_chips`.
2. The model asks for a tool the step does not offer (e.g. `save_booking_details` at step `price`): `is_error=True`, then the speak call still answers. → Task 3 `test_tool_not_allowed_for_step_is_an_error`.
3. The tool saves the Service in this turn: the reply carries no Service chips. → Task 4 `test_service_saved_this_turn_has_no_chips`.
4. A very long history: the newest Message is kept even when it alone is over the character cap. → Task 2 `test_newest_message_kept_even_when_too_long`.
5. The model calls `hand_off`: Handoff copy, Handoff starts, no second AI call. → Task 4 `test_hand_off_tool_gives_handoff_copy`.

---

### Task 1: Step engine (CORE)

**Files:**
- Create: `backend/app/modules/agent/steps.py`
- Test: `backend/tests/unit/test_agent_steps.py`

**Interfaces:**
- Produces:
  - `Step = Literal["collect", "price", "slot", "sent"]`
  - `ALLOWED_TOOLS: dict[Step, frozenset[str]]` — the Global Constraints table.
  - `current_step(missing: Sequence[str]) -> Step` — `"collect"` if any detail is missing, else `"price"`. Comment: Stories 6.5/6.6 add `slot` and `sent` from quote and Booking facts.
  - `ServiceFact` (frozen dataclass: `service_id: str`, `name: str`).
  - `chips_for(step: Step, missing: Sequence[str], services: Sequence[ServiceFact]) -> list[dict[str, str]]` — Service chips `{"type": "service", "service_id", "label"}` only when step is `collect` and `"service_id"` is in `missing`; else `[]`.

- [ ] **Step 1: Write the failing tests**

```python
def test_missing_details_mean_collect():
    assert current_step(["phone"]) == "collect"

def test_no_missing_details_mean_price():
    assert current_step([]) == "price"

def test_collect_allows_save_and_hand_off_only():
    assert ALLOWED_TOOLS["collect"] == {"save_booking_details", "hand_off"}

@pytest.mark.parametrize("step", ["price", "slot", "sent"])
def test_later_steps_allow_hand_off_only(step):
    assert ALLOWED_TOOLS[step] == {"hand_off"}

def test_service_chips_while_service_missing():
    fan = ServiceFact("s1", "Fan repair")
    assert chips_for("collect", ["service_id"], [fan]) == [{"type": "service", "service_id": "s1", "label": "Fan repair"}]

def test_no_chips_once_service_saved():
    assert chips_for("collect", ["phone"], [ServiceFact("s1", "Fan repair")]) == []

def test_no_chips_without_services():
    assert chips_for("collect", ["service_id"], []) == []
```

- [ ] **Step 2: Run, expect FAIL** (`ModuleNotFoundError: app.modules.agent.steps`): `... uv run pytest tests/unit/test_agent_steps.py -q`
- [ ] **Step 3: Implement `steps.py`** (pure; no database, no imports from other modules).
- [ ] **Step 4: Run, expect PASS.**
- [ ] **Step 5: Commit** `feat(agent): derived step, allowed tools, and code-built Service chips`
- [ ] **CHECKPOINT** (CORE): explain to the user; wait.

---

### Task 2: Facts in Transaction 1 + prompt v3 (CORE)

**Files:**
- Create: `backend/app/modules/agent/context.py`, `backend/app/modules/agent/prompts/reply.v3.md`
- Modify: `backend/app/modules/agent/prompts.py` (generic blanks; load `reply.v3`)
- Test: `backend/tests/unit/test_agent_prompts.py`, `backend/tests/unit/test_agent_context.py` (pure parts), `backend/tests/integration/test_agent_context.py` (`read_facts`)

**Interfaces:**
- Consumes: `Step`, `ServiceFact`, `current_step` (Task 1). Front doors: `inbox_service.agent_history`'s rows (passed in), `inbox_service.missing_booking_details`, `business_service.business_name`, `list_active_services`, `business_clock`, `open_hours`.
- Produces:
  - `Prompt.render(**blanks: str) -> str` — replaces each `{key}` with its value via `str.replace` (keep the "no str.format" reason).
  - `REPLY_PROMPT = _load("reply.v3")`, blanks: `{business_name}`, `{step}`, `{missing_details}`, `{services}`, `{open_days}`.
  - `HISTORY_CHAR_LIMIT = 8000`; `cap_history(turns: list[Turn]) -> list[Turn]` — newest-first sum of `len(text)`; keep while ≤ limit; always keep the newest.
  - `TurnFacts` (frozen dataclass): `business_name: str`, `turns: list[Turn]`, `missing: list[str]`, `services: list[ServiceFact]`, `open_days: list[tuple[str, bool]]`.
  - `read_facts(session, conversation_id, history: list[MessageOut]) -> TurnFacts` — the 7 days start today (Business clock), fixed English weekday names (move `_WEEKDAYS` here from `tools.py`).
  - `system_prompt(facts: TurnFacts, missing: Sequence[str]) -> str` — renders `REPLY_PROMPT` with `step=current_step(missing)`; services as `- <service_id>: <name>` lines, or `none (do not ask which Service)`; open days as `Mon: open, Tue: open, …`.
- `reply.v3.md` content: v2's language, style, facts, and collect rules, with these changes: a "Current step: {step}" line; "Services: {services}"; "Open days (next 7 days, from today): {open_days}"; tool rules mention only `save_booking_details` and `hand_off` (call `hand_off` when the Customer asks for a person or the question is outside booking a visit); "While service_id is missing and Services exist, the Customer sees one button per Service under your reply"; at step `price`: thank the Customer and say the team will confirm the booking soon. No word about `list_services`, `get_working_hours`, `show_service_choices`.

- [ ] **Step 1: Write the failing tests**

```python
# unit/test_agent_prompts.py (replace the version test and the "names every tool" test)
def test_reply_prompt_is_v3():
    assert REPLY_PROMPT.version == "reply.v3"

def test_render_fills_every_blank():
    text = REPLY_PROMPT.render(business_name="Test Shop", step="collect", missing_details="phone",
                               services="- s1: Fan repair", open_days="Mon: open")
    assert "{" not in text.replace("{{", "")  # no blank left
    assert "Test Shop" in text and "Current step: collect" in text

def test_prompt_names_only_the_two_tools():
    for name in ("save_booking_details", "hand_off"):
        assert name in REPLY_PROMPT.template
    for gone in ("list_services", "get_working_hours", "show_service_choices"):
        assert gone not in REPLY_PROMPT.template

# unit/test_agent_context.py
def test_history_under_the_cap_is_unchanged(): ...          # 3 short turns in, same 3 out
def test_oldest_turns_dropped_over_the_cap(): ...           # 3 turns of 5000 chars -> the newest 1 only
def test_newest_message_kept_even_when_too_long(): ...      # 1 turn of 9000 chars -> kept
def test_system_prompt_lists_services_without_price(): ...  # "- s1: Fan repair" in text; "499" not in text
def test_system_prompt_says_none_without_services(): ...    # "none (do not ask which Service)" in text
def test_system_prompt_step_follows_missing(): ...          # missing [] -> "Current step: price"

# integration/test_agent_context.py (fixed clock: Monday; Sunday closed; make_shop)
def test_read_facts_has_services_open_days_and_missing(sign_up_owner):
    # facts.services == [ServiceFact(str(service_id), "Fan repair")]
    # [d for d, _ in facts.open_days] == ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    # ("Sun", False) in facts.open_days and ("Mon", True) in facts.open_days
    # facts.missing == ["name", "phone", "address", "problem", "service_id"]
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** `prompts.py` change, `reply.v3.md`, `context.py`.
- [ ] **Step 4: Run, expect PASS** (unit + the new integration file).
- [ ] **Step 5: Commit** `feat(agent): read the turn's facts in Transaction 1; prompt reply.v3`
- [ ] **CHECKPOINT** (CORE).

---

### Task 3: Tool registry with two tools (CORE)

**Files:**
- Modify: `backend/app/modules/agent/tools.py`, `backend/app/modules/inbox/service.py:240` (`SERVICE_ERROR`)
- Test: `backend/tests/integration/test_agent_tools.py`, `backend/tests/integration/test_booking_details.py:95`

**Interfaces:**
- Consumes: `ALLOWED_TOOLS`, `Step` (Task 1).
- Produces:
  - `TOOLS = (save_booking_details, hand_off)`; `hand_off` has `NO_ARGUMENTS`; its description: "Hand the chat to a person from the team. Use it when the Customer asks for a person, or asks about something other than booking a visit." `save_booking_details`'s `service_id` description: "The chosen Service's id from the Services list."
  - `tools_for(step: Step) -> tuple[ToolSpec, ...]` — `TOOLS` filtered by `ALLOWED_TOOLS[step]`, in `TOOLS` order.
  - `ToolOutcome` (frozen dataclass): `step: ToolStep`, `missing: list[str] | None` (the details still missing after a save; `None` when nothing was saved).
  - `run_tool(conversation_id, call: ToolCall, allowed: frozenset[str]) -> ToolOutcome` — a name not in `allowed` → `{"error": "tool not allowed now"}`, `is_error=True`, no transaction work. `hand_off` is never run here (the turn handles it); if it reaches `run_tool`, treat it as unknown.
  - Removed: `list_services`, `get_working_hours`, `show_service_choices`, `TurnState`, `CHIPS_RESULT`, `NO_SERVICE_RESULT`, `SERVICE_SAVED_RESULT`.
  - `SERVICE_ERROR = "Not one of this Business's Services. Use a service_id from the Services list."`

- [ ] **Step 1: Update tests first**
  - `test_two_tools_are_defined`: `[t.name for t in TOOLS] == ["save_booking_details", "hand_off"]`.
  - `test_tools_for_steps`: `[t.name for t in tools_for("collect")] == ["save_booking_details", "hand_off"]`; `tools_for("price")` → `["hand_off"]`.
  - `test_tool_not_allowed_for_step_is_an_error`: `run_tool(chat, save call, frozenset({"hand_off"}))` → `is_error` and the chat's name is NOT saved.
  - `test_save_booking_details_tool_saves_and_reports_missing`: also `outcome.missing == ["address", "problem", "service_id"]`.
  - Keep (adapted to `outcome.step` and `allowed=ALLOWED_TOOLS["collect"]`): field error is not a tool error, unknown tool, bad arguments, no PII in logs or spans.
  - Delete: list_services no price, working hours (moved to Task 2), the three `show_service_choices` tests (moved to Task 1 and Task 4).
  - `test_booking_details.py:95`: expect the new `SERVICE_ERROR` text.
- [ ] **Step 2: Run, expect FAIL** (`ImportError: tools_for`).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** both test files, expect PASS.
- [ ] **Step 5: Commit** `refactor(agent): two tools, offered per step; list_services, get_working_hours, show_service_choices removed`
- [ ] **CHECKPOINT** (CORE).

---

### Task 4: The turn acts, then speaks (CORE)

**Files:**
- Modify: `backend/app/modules/agent/turn.py`, `backend/app/modules/agent/reply.py`, `backend/app/modules/agent/metered.py` (`NoReplyReason` + `"hand_off"`), `backend/app/modules/inbox/service.py:200` (`HANDOFF_COPY_REASONS` + `"hand_off"`)
- Test: `backend/tests/integration/test_agent_reply.py`

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces:
  - `TurnRecord` (mutable dataclass, filled by `run_turn`, read by Task 5): `step_before: Step`, `step_after: Step`, `tool: str | None = None`, `ai_calls: int = 0`, `cost_micro_usd: int = 0`.
  - `run_turn(ai, business_id, conversation_id, facts: TurnFacts, turn_deadline: float, record: TurnRecord) -> TurnResult`. Order:
    1. `step = current_step(facts.missing)`; act call: `tools=tools_for(step)`, `may_call_tools = time left > FINAL_RESERVE_SECONDS`.
    2. Each AI reply: `record.ai_calls += 1`; add `cost_micro_usd(ai.model_id, in, out)`.
    3. No tool call → `TurnResult(text, chips_for(step, facts.missing, facts.services))`.
    4. Tool call with tools off → `NoAIReply("ai_failed")` (keep today's guard).
    5. `hand_off` → `NoAIReply("hand_off")`, no more calls.
    6. Else `run_tool(..., ALLOWED_TOOLS[step])`; `SQLAlchemyError, NotFound` → `NoAIReply("tool_failed")`. `missing = outcome.missing if not None else facts.missing`; new step.
    7. Speak call: `system_prompt(facts, missing)`, same `tools`, `steps=[outcome.step]`, `may_call_tools=False`. A tool call here → `NoAIReply("ai_failed")`. Return text + `chips_for(new_step, missing, facts.services)`.
  - `MAX_TOOL_CALLS` is removed. Header comment: "act, then speak: at most 2 AI calls now; Story 6.7 adds one rewrite (3 in all)".
  - `reply._answer_locked`: Transaction 1 calls `context.read_facts(session, conversation_id, history)`; `facts.turns` is already capped. `_turns` moves to `context.py`.

- [ ] **Step 1: Update and add tests** (`test_agent_reply.py`; `RecordingAI` also records `[t.name for t in tools]`):
  - Keep: `test_agent_saves_details_through_a_tool` (meaning unchanged).
  - `test_service_question_carries_chips`: no script; one Service; reply actions == one Service chip.
  - `test_no_services_means_no_chips`: no Service; reply actions == `[]`.
  - `test_service_saved_this_turn_has_no_chips`: script saves `name`+`service_id`; actions == `[]`.
  - `test_second_call_has_tools_off` (replaces the 5th-call test): script of 2 save calls → `may_call_tools == [True, False]`, reply saved.
  - `test_act_offers_only_the_step_tools`: all 5 details saved before the turn (step `price`) → first call's tools == `["hand_off"]`.
  - `test_hand_off_tool_gives_handoff_copy`: script `[hand_off]` → saved body == `inbox.service.HANDOFF_STARTED_TEXT`, chat state `handoff`, one AI call.
  - `test_each_ai_call_in_the_loop_counts_against_the_cap`: 1 tool + answer → cap counter == 2.
  - `test_turn_stops_a_tool_call_when_tools_are_off`: `len(ran) == 1`.
  - Rename `list_services` → `save_booking_details` (args `{"name": "Asha"}`) in the low-time, tools-off, database-error, and not-found tests.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** `turn.py`, `reply.py`, reason word in `metered.py` and `inbox/service.py`.
- [ ] **Step 4: Run** `tests/integration/test_agent_reply.py tests/integration/test_agent_tools.py tests/integration/test_booking_details.py tests/unit -q`, expect PASS.
- [ ] **Step 5: Commit** `feat(agent): act, then speak — one tool, the reply sees its real result`
- [ ] **CHECKPOINT** (CORE).

---

### Task 5: The "agent turn finished" log line (STANDARD)

**Files:**
- Modify: `backend/app/modules/agent/reply.py`
- Test: `backend/tests/integration/test_agent_reply.py`

**Interfaces:**
- Consumes: `TurnRecord` (Task 4), `pricing.cost_usd`-style rounding (micro-dollars ÷ 1 000 000).
- Produces: in `_answer_locked`, after Transaction 1 decided a turn runs (not for "not owed"), one INFO line `"agent turn finished"`, extra: `step_before`, `step_after`, `tool`, `ai_calls`, `cost_usd`, `outcome` — `"replied"`, `"dropped"`, or the fallback reason (`chat_limit` with `ai_calls=0`). `cost_usd` = answered calls only (each failed call already has its own `ai call finished` line).

- [ ] **Step 1: Tests**
  - `test_turn_log_line_after_a_tool_turn`: script save → fields == `("collect", "collect", "save_booking_details", 2, "replied")`, `cost_usd == 0` with FakeAI.
  - `test_turn_log_line_on_fallback`: StubAI fails → `outcome == "ai_failed"`.
  - `test_turn_log_has_no_customer_text`: send a unique text with a phone; no log record's message or extras contain it.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.**
- [ ] **Step 5: Commit** `feat(agent): one "agent turn finished" log line per turn`

---

### Task 6: Import rule, docs, full verification (BOILERPLATE)

**Files:**
- Modify: `backend/pyproject.toml` (agent forbidden list + `"app.modules.bookings.slots"`), `_bmad-output/implementation-artifacts/sprint-status.yaml` (`6-11-…: done` on this branch), comments that still name the removed tools (`reply.py` header, `fake.py` script comment if needed).

- [ ] **Step 1:** Add the import-linter line. Run `uv run lint-imports` → all contracts KEPT.
- [ ] **Step 2:** `grep -rn "list_services\|get_working_hours\|show_service_choices\|MAX_TOOL_CALLS" backend/app/modules/agent backend/app/modules/inbox` → only `reply.v2.md` (kept for old traces).
- [ ] **Step 3:** Ruff + mypy/pyright as CI runs them; full backend suite in parts (unit, then integration in two halves — low memory).
- [ ] **Step 4:** Manual check on Groq with fake data (spec risk note): 3 chats — gives name+phone, asks for a person, asks a price. Note latency per call.
- [ ] **Step 5: Commit** `chore: agent may not import bookings.slots; Story 6.11 status`
- [ ] Then: mattpocock code-review, Opus whole-branch review, PR closing #92, after-story steps.
