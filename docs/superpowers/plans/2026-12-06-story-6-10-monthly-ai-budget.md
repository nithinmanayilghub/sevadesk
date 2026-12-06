# Story 6.10 — A monthly AI budget stops surprise bills — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every AI call reserves money from one global monthly wallet first, settles the real cost after, warns once at 80 %, and hands off at 100 %; a chat with too many Agent replies in 24 h hands off; a paid model with no price refuses to start.

**Architecture:** The wallet is one Redis counter `spend:global:<YYYY-MM>` in micro-dollars, in `agent/cap.py` next to the daily cap. `agent/metered.py` (the only way the Agent calls the AI) adds the reserve/settle around each call. `agent/pricing.py` turns tokens into whole micro-dollars. Each adapter carries its own output-token limit, so the reserve is a true worst case. `inbox` counts Agent replies per chat and owns the reason → copy table.

**Tech Stack:** Python 3.14, FastAPI worker (SAQ), redis-py on Valkey, SQLAlchemy, pytest (backend tests run in WSL: `wsl --cd <repo>/backend uv run pytest ...`).

**Spec:** `_bmad-output/planning-artifacts/epics.md` → Story 6.10 (issue #91); design in `docs/agent-architecture-v2.md` → "Layer 5".

## Global Constraints

- Key: `spend:global:<YYYY-MM>`, UTC month, whole micro-dollars (1 USD = 1_000_000). No `business_id` (AD-3 exception, already in the spine).
- `AGENT_MONTHLY_BUDGET_USD` default `3`.
- Warning at 80 %: log message exactly `agent budget warning`, once per month (a `SET NX` flag key).
- Reasons: `monthly_budget`, `chat_limit` (new). Handoff copy for `daily_cap`, `monthly_budget`, `chat_limit`, `guardrail`; FR-22 copy for every other reason.
- Redis error while counting → `cap_unavailable` (fail closed).
- Paid providers = `openai`, `claude`. No price in `pricing.py` → `get_ai()` raises `AIConfigError`.
- Logs never hold Message text or personal data (AD-13).

## Decisions made here (not in the spec)

- Output token limits: `AI_MAX_TOKENS = {"claude": 4096, "openai": 1024, "groq": 1024}` in `agent/ai.py`. Claude keeps 4096 (thinking). OpenAI runs `reasoning_effort="none"`; a 1–3 sentence reply or one tool call fits in 1024.
- Reserve input tokens = a true worst case: the UTF-8 byte count of everything sent (system, turns, step arguments and results, tool specs as JSON) plus `MESSAGE_OVERHEAD_TOKENS = 1_000`. A token is never smaller than one byte, so bytes ≥ tokens. This over-reserves (about 4× for English); settle gives the rest back.
- Budget in micro-dollars: `round(settings.agent_monthly_budget_usd * 1_000_000)` (`int()` would lose one micro-dollar for values like 2.01).
- Refuse rule: refuse when the spend BEFORE this call is already at the budget (`total - reserve >= budget`), or when this call would pass it (`total > budget`). The first part stops a free model (reserve 0) once the wallet is full.
- Races: `INCRBY` then compare, then `DECRBY` on a refusal. A big call that is refused can, for a moment, make a smaller call at the same time get refused too. That fails safe (fewer calls, never more spend), so no Lua script. If the warning `SET` fails after the `INCRBY`, the reserve stays counted: also fail safe.
- Month: `metered_reply` reads `utc_month()` ONCE and passes it to both reserve and settle, so a call at 00:00 UTC on the 1st settles into the month it reserved from. Settle also sets the TTL (`EXPIRE nx`).
- Chat limit: `MAX_AGENT_REPLIES_PER_CHAT = 40` Agent replies in 24 h (a full booking chat needs about 10–15).
- Order in `metered_reply`: time left → daily cap → budget reserve → time left again → call → settle. Daily cap first, so a daily refusal never has to undo a reserve. A budget refusal keeps its daily slot, like every other refused call.
- Settle happens only after a known outcome (reply, `AIFailed`, or the second time check). Any other exception keeps the reserve counted: it fails safe.
- The 80 % warn percent is a constant (`BUDGET_WARN_PERCENT = 80`), not an env var: a fixed value needs no config. Task 6 updates `docs/agent-architecture-v2.md` to match.
- Warning flag key: `spend:global:<YYYY-MM>:warned`, so it stays inside the AD-3 exception for `spend:global:*`.

## Review Focus

1. Two calls race at the edge of the budget → at most the budget is reserved; the refused call's reserve is removed (test in Task 2).
2. The AI fails after the reserve → the counter is settled with the billed tokens of the `AIFailed`, not left at the reserve (Task 3).
3. Not enough time after the reserve → the reserve is undone (settle with 0 real cost) (Task 3).
4. Redis fails during settle → the reply still goes out; one warning line, no text (Task 3).
5. An Agent reply older than 24 h does not count toward the chat limit; system fallbacks never count (Task 4).

---

### Task 1: Prices in micro-dollars, per-provider token limits, fail closed on no price

**Files:**
- Modify: `backend/app/modules/agent/pricing.py`, `backend/app/modules/agent/ai.py` (`AI_MAX_TOKENS`, `AIModel`, `get_ai`), `backend/app/modules/agent/adapters/{chat_completions,openai_api,groq,claude,fake}.py`
- Modify (stubs get `max_output_tokens`): `RecordingAI` (`tests/unit/test_agent_metered.py:22`), `Refuses` (`tests/integration/test_agent_cap.py:99`), `StubAI` (`tests/integration/test_agent_reply.py:27, 141, 195`). Not `test_agent_llm_trace.py`: `traced_reply` never reads it.
- Test: `backend/tests/unit/test_agent_pricing.py`, `backend/tests/unit/test_agent_ai.py`

**Interfaces — Produces:**
- `pricing.has_price(model_id: str) -> bool`
- `pricing.cost_micro_usd(model_id: str, input_tokens: int, output_tokens: int) -> int` — `ceil(input_tokens * in_price + output_tokens * out_price)` (USD per 1M tokens × tokens = micro-dollars); unknown model → 0.
- `ai.AI_MAX_TOKENS: dict[str, int]`; `AIModel.max_output_tokens: int`; each adapter sets it from `AI_MAX_TOKENS[<provider>]` and sends it as the provider's output limit. `FakeAI.max_output_tokens = 0`.

- [ ] **Step 1: Failing tests**
  - `test_cost_in_micro_dollars`: `cost_micro_usd("gpt-6-luna", 1_000, 100) == 150` (1000×0.10 + 100×0.50).
  - `test_micro_cost_rounds_up`: `cost_micro_usd("gpt-6-luna", 1, 0) == 1` (0.1 → 1: never under-count).
  - `test_unknown_model_has_no_price`: `has_price("fake") is False`, `has_price("gpt-6-luna") is True`, `cost_micro_usd("fake", 10, 10) == 0`.
  - `test_get_ai_refuses_a_paid_model_with_no_price` (parametrize `openai`, `claude`): settings provider + model `"no-such-model"` → `pytest.raises(AIConfigError)`.
  - `test_get_ai_allows_free_providers_with_no_price` (parametrize `groq` in `app_env="local"`, `fake`): an unpriced model starts.
  - `test_each_adapter_sends_its_own_output_limit`: change the two existing `max_completion_tokens == AI_MAX_TOKENS` asserts to `== AI_MAX_TOKENS["openai"]` / `["groq"]`; Claude's `max_tokens == AI_MAX_TOKENS["claude"]`; each adapter's `max_output_tokens` equals its entry.
- [ ] **Step 2: Run** `wsl --cd "<repo>/backend" uv run pytest tests/unit/test_agent_pricing.py tests/unit/test_agent_ai.py -q` → FAIL (names missing).
- [ ] **Step 3: Implement.** `chat_completion_reply` gets a `max_output_tokens: int` parameter. `get_ai` checks `has_price` for `claude`/`openai` before building the adapter; message: `"AI_MODEL has no price in agent/pricing.py. A paid model needs one (NFR-7)."` Update the pricing header comment (unknown = 0 only for free models). Add `max_output_tokens = 0` to test stubs.
- [ ] **Step 4: Run** the full unit suite → PASS.
- [ ] **Step 5: Commit** `feat(agent): micro-dollar prices, per-provider token caps, no start without a price`

### Task 2: The monthly wallet in `cap.py` (CORE)

**Files:**
- Modify: `backend/app/core/settings.py` (`agent_monthly_budget_usd: PositiveFloat = 3.0`), `backend/app/modules/agent/cap.py`
- Modify: `infra/compose/.env.example`, `infra/compose/docker-compose.yml`, `infra/demo/docker-compose.yml` (add `AGENT_MONTHLY_BUDGET_USD`, default 3, next to `AGENT_DAILY_CAP`)
- Test: `backend/tests/integration/test_agent_budget.py` (real Redis)

**Interfaces — Produces:**
- `cap.budget_key(month: str) -> str` → `"spend:global:2026-12"`; `cap.utc_month() -> str` (`"YYYY-MM"`).
- `cap.reserve_spend(micro_usd: int, month: str) -> bool` — one pipeline `INCRBY` + `EXPIRE nx`; if `total - micro_usd >= budget or total > budget`: `DECRBY` the same amount, return False. Else, if total ≥ 80 % of budget, `SET spend:global:<month>:warned 1 NX EX <ttl>`; when that SET wins, log WARNING `agent budget warning` with `spent_micro_usd` and `budget_micro_usd`. Return True. Raises `RedisError` (caller decides).
- `cap.settle_spend(delta_micro_usd: int, month: str) -> None` — one pipeline `INCRBY delta` + `EXPIRE nx` (delta may be negative).
- `cap.budget_micro_usd() -> int` — `round(settings.agent_monthly_budget_usd * 1_000_000)`.
- Constants: `BUDGET_WARN_PERCENT = 80`, `SPEND_TTL_SECONDS = 40 * 24 * 3600`.

- [ ] **Step 1: Failing tests** (budget patched to $0.001 = 1000 micro in a fixture)
  - `test_budget_key_shape`: `budget_key("2026-12") == "spend:global:2026-12"`.
  - `test_reserve_allows_up_to_the_budget_then_refuses`: `[reserve_spend(400, M) for _ in range(3)] == [True, True, False]`; counter after == 800 (the refused reserve is removed).
  - `test_exactly_the_budget_is_allowed`: `reserve_spend(1000, M) is True`, then `reserve_spend(1, M) is False`.
  - `test_settle_corrects_the_counter`: reserve 400, `settle_spend(-250, M)` → counter == 150.
  - `test_warning_logs_once_per_month`: reserve 500 (no line), reserve 300 (one `agent budget warning` line), reserve 100 (no second line); a new month `M2` crossing 80 % logs again.
  - `test_new_month_starts_at_zero`: fill `M`, then `reserve_spend(400, "2027-01") is True`.
  - `test_budget_key_gets_a_ttl`: `0 < ttl <= SPEND_TTL_SECONDS`; also after a `settle_spend` on a missing key.
  - `test_a_full_wallet_refuses_a_free_call`: counter at the budget → `reserve_spend(0, M) is False`.
  - `test_reserves_race_safely`: 10 threads × `reserve_spend(400, M)`, budget 1000 → exactly 2 True, counter == 800.
  - `test_budget_in_micro_dollars_rounds` (unit, `tests/unit/test_settings.py` or the budget file): budget 2.01 → `budget_micro_usd() == 2_010_000`.
  - `test_budget_must_be_positive` (unit, `tests/unit/test_settings.py`): `AGENT_MONTHLY_BUDGET_USD=0` and `-1` raise `ValidationError`.
- [ ] **Step 2: Run** `wsl --cd "<repo>/backend" uv run pytest tests/integration/test_agent_budget.py -q` → FAIL.
- [ ] **Step 3: Implement** in `cap.py`, with a header block explaining reserve first / settle after and micro-dollars.
- [ ] **Step 4: Run** → PASS. Also `tests/unit/test_settings.py`.
- [ ] **Step 5: Commit** `feat(agent): global monthly AI wallet with reserve, settle and one 80% warning`
- [ ] **CHECKPOINT** (CORE task): explain reserve/settle to the user.

### Task 3: `metered_reply` uses the wallet (CORE)

**Files:**
- Modify: `backend/app/modules/agent/metered.py`
- Test: `backend/tests/unit/test_agent_metered.py`

**Interfaces — Consumes:** Task 1 `cost_micro_usd`, `RESERVE_INPUT_TOKENS`, `ai.max_output_tokens`; Task 2 `reserve_spend`, `settle_spend`.
**Produces:** `NoReplyReason` gains `"monthly_budget"` and `"chat_limit"`.

Reserve = `cost_micro_usd(ai.model_id, worst_input_tokens(system, turns, steps, tools), ai.max_output_tokens)`. `month = cap.utc_month()` is read once and passed to reserve and settle. After a known outcome, `settle_spend(real - reserve, month)` where real = `cost_micro_usd(model, *tokens)` (tokens from the reply, from `AIFailed`, or `(0, 0)` when the second time check skips the call). A `RedisError` in settle → WARNING `agent budget settle failed` (no text), never fails the reply.

New in `metered.py`: `worst_input_tokens(system: str, turns: Sequence[Turn], steps: Sequence[ToolStep], tools: Sequence[ToolSpec]) -> int` = UTF-8 bytes of `json.dumps([system, [t.text for t in turns], [[s.call.name, s.call.arguments, s.result] for s in steps], [[t.name, t.description, t.parameters] for t in tools]], ensure_ascii=False)` + `MESSAGE_OVERHEAD_TOKENS` (1_000).

- [ ] **Step 1: Failing tests** (a `Wallet` stub, **autouse**, patched over `cap.reserve_spend` / `cap.settle_spend`, recording calls, so NO test in this file reaches Redis; the stub AI uses `model_id = "gpt-6-luna"`, `max_output_tokens = 1024`)
  - `test_worst_input_counts_bytes`: Devanagari text counts 3 bytes per letter; result ≥ the byte length of the system text + 1_000.
  - `test_reserves_the_worst_case_then_settles_the_real_cost`: reserve == `cost_micro_usd("gpt-6-luna", worst_input_tokens(...), 1024)`; settle == `cost_micro_usd("gpt-6-luna", 7, 2) - reserve`; reserve and settle got the same month.
  - `test_settle_uses_the_reserve_month`: `utc_month` patched to return `"2026-12"` then `"2027-01"` → settle month == `"2026-12"`.
  - `test_unexpected_error_keeps_the_reserve`: AI raises `RuntimeError` → it propagates, no settle call.
  - `test_over_the_budget_still_uses_a_daily_slot`: reserve False → the `slots` stub recorded one take.
  - Update `test_time_is_measured_again_after_the_cap` so the slow step still comes before the second time check (it now passes the wallet stub).
  - `test_over_the_budget_makes_no_call`: reserve returns False → `NoAIReply("monthly_budget")`, no AI call, no settle.
  - `test_wallet_redis_down_fails_closed`: reserve raises `ConnectionError` → `cap_unavailable`, no call.
  - `test_failed_call_settles_its_billed_tokens`: `AIFailed("refusal", 5, 3)` → settle == `cost(5, 3) - reserve`.
  - `test_skipped_call_after_the_reserve_gives_it_back`: slow reserve (sleep 0.3) with `MIN_AI_SECONDS + 0.2` left → `deadline`, settle == `-reserve`.
  - `test_settle_failure_still_returns_the_reply`: settle raises `ConnectionError` → reply returned; one `agent budget settle failed` WARNING.
  - `test_over_the_daily_cap_reserves_nothing`: daily cap False → no reserve call.
  - Extend `test_metered_reply_is_the_only_caller_of_the_cap_and_the_trace` to include `reserve_spend(` and `settle_spend(`.
- [ ] **Step 2: Run** `... pytest tests/unit/test_agent_metered.py -q` → FAIL.
- [ ] **Step 3: Implement**; update the header comment's numbered order.
- [ ] **Step 4: Run** unit suite + `tests/integration/test_agent_cap.py tests/integration/test_agent_reply.py` → PASS.
- [ ] **Step 5: Commit** `feat(agent): every AI call reserves from and settles to the monthly wallet`
- [ ] **CHECKPOINT** (CORE task).

### Task 4: Chat limit + the reason → copy table

**Files:**
- Modify: `backend/app/modules/inbox/repository.py` (`MessageRepository.count_agent_since`), `backend/app/modules/inbox/service.py` (`agent_replies_since`, `HANDOFF_COPY_REASONS`, `save_fallback_reply`), `backend/app/modules/agent/reply.py` (`MAX_AGENT_REPLIES_PER_CHAT = 40`, check in Transaction 1, docstring reason list)
- Test: `backend/tests/integration/test_agent_budget.py` (end-to-end cases), `backend/tests/integration/test_agent_fallback.py` (copy table)

**Interfaces — Produces:**
- `inbox_service.agent_replies_since(session, conversation_id: uuid.UUID, since: datetime) -> int` — Messages with `author_type == "agent"` and `created_at >= since` in this chat.
- `inbox_service.HANDOFF_COPY_REASONS = frozenset({"daily_cap", "monthly_budget", "chat_limit", "guardrail"})`.
- In `reply._answer_locked`, right after `history is None` check: `if agent_replies_since(..., now(UTC) - 24h) >= MAX_AGENT_REPLIES_PER_CHAT: return "chat_limit"` (read at call time, so tests can patch it).

- [ ] **Step 1: Failing tests**
  - `test_chat_limit_hands_off_without_an_ai_call` (limit patched to 1): send + answer → Agent reply; send again + answer with a recording FakeAI → no call, newest is system `HANDOFF_STARTED_TEXT`, state `handoff`.
  - `test_old_agent_replies_do_not_count` (limit 1): first reply's `created_at` set 25 h back → next turn calls the AI.
  - `test_other_chats_do_not_count` (limit 1): an Agent reply in a second Conversation of the same Business → this chat's turn still calls the AI.
  - `test_over_the_budget_hands_off_with_the_handoff_copy`: set `spend:global:<utc_month()>` to the budget → no AI call, `HANDOFF_STARTED_TEXT`, state `handoff`, body has no "budget".
  - `test_reason_picks_the_copy` (parametrize): `daily_cap`, `monthly_budget`, `chat_limit`, `guardrail` → `HANDOFF_STARTED_TEXT`; `ai_failed`, `deadline`, `cap_unavailable` → `AGENT_FALLBACK_TEXT`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** full backend suite (unit + integration) and `ruff`, `lint-imports` → PASS.
- [ ] **Step 5: Commit** `feat(agent): chat turn limit and Handoff copy for budget reasons`

### Task 5: Grafana alert doc + status

**Files:**
- Modify: `infra/grafana/agent-cost-alert.md` (new section "Monthly budget warning": LogQL `sum(count_over_time({service_name="sevadesk-worker"} |= "agent budget warning" [1h]))`, above 0, No data = OK; fix the line "a model not in it counts as $0"; list the wallet as the first guard)
- Modify: `_bmad-output/implementation-artifacts/sprint-status.yaml` (`6-10-...: done`, on the branch before merge)

- Also modify: `docs/agent-architecture-v2.md:227-228` (warn percent is a constant), the glossary's "Metered AI call" entry (new reasons, wallet step), and code comments: `metered.py` header steps, `turn.py:12-13`, `reply.py:11-12, 103-104`, `inbox/service.py:187-208`.

- [ ] **Step 1:** Edit docs and comments.
- [ ] **Step 2: Commit** `docs: monthly budget alert and Story 6.10 status`

### Task 6: Definition of Done

- [ ] **Step 1:** Full backend suite + `ruff` + `lint-imports` + frontend untouched check. Evals: `evals/` does not call the adapters yet (runner uses `placeholder_agent`), so no eval run changes; say so in the PR.
- [ ] **Step 2: USER-ONLY:** create the Grafana alert from the doc and fire it once (temporary threshold, like Story 6.3); check the `ai call finished` lines still show `cost_usd` in Loki after one demo/local message.
- [ ] **Step 3:** mattpocock code-review, then the Opus whole-branch review; fix findings with regression tests.
- [ ] **Step 4:** After-story (`docs/agents/after-story.md`): Understanding Gate, hands-on task, learning note.
- [ ] **Step 5:** PR closes #91.
