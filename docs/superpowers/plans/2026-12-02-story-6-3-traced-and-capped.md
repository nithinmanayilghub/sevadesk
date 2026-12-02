# Story 6.3: Every AI call is traced and capped — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task (CLAUDE.md §4: native build, checkpoint after each CORE task, one Opus whole-branch review at the end). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each AI call is recorded in Langfuse (prompt version, model, tokens, cost, latency, masked, linked to the OTel trace), each Business has a daily AI-call cap in Redis, and a Grafana alert watches the daily Agent cost. Then the demo switches from the fake AI to a real AI: Groq's free tier (user decision 2026-12-02; the plan first said Claude Haiku 5.5).

**Architecture:** The AI port now returns token counts with the text (and `AIFailed` carries them when a billed call fails). A new `agent/llm_trace.py` wraps every AI call: it opens a Langfuse "generation", calls the adapter, records usage and cost, and writes one `ai call finished` log line (no text) that Loki keeps for the cost alert. Langfuse gets its OWN TracerProvider, so Message text goes only to Langfuse (masked), never to Grafana; the span still joins the job's trace because the OTel parent comes from the current context. A new `agent/cap.py` runs `INCR` on `cap:<business_id>:<UTC date>` before each AI call; over the cap the job saves the Handoff copy and starts a Handoff.

**Tech Stack:** Python 3.14, langfuse 5.1.0 (already added by `uv add`), anthropic 2.3.0, openai 3.42.0, redis-py, OpenTelemetry SDK 1.45.2, pytest + Testcontainers.

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 6.3: Every AI call is traced and capped"; AD-12, AD-13 in `_bmad-output/planning-artifacts/architecture/architecture-seva-desk-2026-11-01/ARCHITECTURE-SPINE.md`; UX copy in `_bmad-output/planning-artifacts/ux-designs/ux-seva-desk-2026-11-01/EXPERIENCE.md` (Voice table).

**Revision 2 (2026-12-02):** an Opus plan review found 17 gaps. Fixed below: third-party import guard (`test_otel_only.py`), Langfuse per-key singleton in tests, unmasked provider error text in span events, missing-key behaviour on demo, empty-string env switching Langfuse on, Haiku 5.5 thinking vs `max_tokens`, cost lost on failed calls, Redis down during the cap check, no test that text stays out of Tempo, address-masking decision, log line placement, `time_left` after INCR, duplicate warning, broken test stubs, compose TDD, Langfuse env leaking into tests, DoD items. Not taken: gap 17 (one shared "cap + trace" function for 6.4/6.7) — only one AI call site exists in this story; 6.4 moves the cap check when it adds the tool loop.

## Global Constraints

- Redis key: `cap:<business_id>:<YYYY-MM-DD>` (AD-3: purpose first, then `business_id`). The day is the **UTC** date (Consistency Conventions: time in UTC). In IST the count resets at 05:30.
- Cap check: atomic `INCR` FIRST, then compare. Never read-then-call (AD-12). Each AI call counts, also a call that then fails.
- Cap value: `Settings.agent_daily_cap: PositiveInt = 200` (env `AGENT_DAILY_CAP`; NFR-7: 200 on demo).
- Over the cap, the Customer sees exactly `Connecting you to the team. Someone will reply here.` (UX Voice table, "Handoff started"). No word about a cap.
- Redis down during the cap check → fail closed: no AI call, the FR-22 fallback copy right away (reason `cap_unavailable`). Never overspend (NFR-7).
- Langfuse records: prompt version (`reply.v1`), model id, input/output tokens, cost in USD, latency. Input and output pass through `core.masking.mask` (AR-11).
- Prices (USD per 1M tokens, Anthropic list price, prompts under 100K tokens): `claude-haiku-5-5` 0.10 in / 0.50 out; `claude-sonnet-5-5` 2.00 in / 10.00 out. Any other model (Groq, `fake`) costs 0.
- Logs, Grafana spans, and Langfuse span events/status never hold Message text or raw provider error text (AD-13). Only Langfuse input/output get the masked text.
- Langfuse config lives in `Settings` (`langfuse_public_key`, `langfuse_secret_key: SecretStr`, `langfuse_base_url`). A missing OR blank public key = Langfuse off; the reply still works.
- **Address masking (user decision, 2026-12-02): accept + record.** The regex masks phone numbers; a free-text address in a Customer turn is not found. Record this in `docs/learning/gaps.md` and the PR body; set Langfuse project data retention to 30 days; Story 6.4 masks fields named like `address` in tool arguments.
- Claude adapter: `output_config={"effort": "low"}` (a 1–3 sentence chat reply; Haiku 5.5 thinks by default at `medium`, and thinking tokens count against `max_tokens`). `AI_MAX_TOKENS` rises to 4096 so thinking cannot cut a reply short.
- Demo worker: ~~Claude Haiku 5.5~~ **Groq** (`AI_PROVIDER=groq`, `AI_MODEL=llama-3.3-70b-versatile`) — user decision 2026-12-02: $0 cost; Groq allowed in `demo`; AD-11 and project-seed updated; the Chat Page shows "This is a demo. Please do not type real personal details." when the API says `demo: true` (`APP_ENV=demo` on backend and worker). Keys required with `${VAR:?...}`. Staging stays `fake`.
- Out of scope: FR-19 language evals (Story 7.2), the 4-tool-call cap (Story 6.4), the Handoff copy for agent-triggered handoffs (Story 6.7).

## Review Focus

1. **Langfuse is off, blank, or down** → the reply must still save; tracing never raises into the job. Tests in Task 2 (`test_traced_reply_works_with_langfuse_off`, `test_blank_key_means_off`).
2. **Cap edge: call number 200 is allowed, 201 is not**; two Businesses have separate counters; Redis down = fail closed. Tests in Task 3.
3. **No text outside Langfuse input/output.** A phone number never reaches Langfuse in plain text (`test_generation_input_is_masked`); no provider error text in span events/status (`test_failed_call_is_recorded_as_error`); no Langfuse attribute or Message text reaches the global (Tempo) provider (`test_message_text_never_reaches_tempo`).
4. **A failed AI call still costs a cap slot, still shows in Langfuse** with level ERROR, and keeps its billed tokens.
5. **The counter key must expire** (`test_cap_key_gets_a_ttl`).

---

### Task 0: Start the story — BOILERPLATE

- [ ] Set `6-3-every-ai-call-is-traced-and-capped: in-progress` in `_bmad-output/implementation-artifacts/sprint-status.yaml`. Commit with the plan: `docs(6.3): implementation plan; story in progress`.

---

### Task 1: The AI port returns token usage — CORE

**Files:**
- Modify: `backend/app/modules/agent/ai.py` (add `AIReply`; `AIFailed` gets `input_tokens`/`output_tokens`; `AI_MAX_TOKENS = 4096`; `AIModel.reply` returns `AIReply`)
- Modify: `backend/app/modules/agent/adapters/claude.py` (usage, `output_config` effort low), `groq.py`, `fake.py`
- Modify: `backend/app/modules/agent/reply.py:129` (read `.text` for now; Task 2 replaces the call)
- Test: `backend/tests/unit/test_agent_ai.py` (helper stubs `_response()` ~line 110 and `StubCompletions` get a `usage`), and the fake AIs in `backend/tests/integration/test_agent_reply.py` (~29, ~137, ~191) return `AIReply`

**Interfaces:**
- `@dataclass(frozen=True) class AIReply: text: str; input_tokens: int; output_tokens: int`.
- `class AIFailed(Exception): def __init__(self, reason: str, input_tokens: int = 0, output_tokens: int = 0)` — `str(error)` stays the reason only.
- `AIModel.reply(system, turns, timeout_seconds) -> AIReply`.

- [ ] **Step 1: Write the failing tests** in `tests/unit/test_agent_ai.py`:
  - `test_fake_ai_reports_usage`: `FakeAI().reply("one two", [Turn("customer","a b c")], timeout_seconds=T)` → `.text == "Fake reply: a b c"`, `.input_tokens == 5` (word count of system + every turn), `.output_tokens == 5` (word count of the reply text).
  - `test_claude_reports_usage`: stub response with `usage.input_tokens=12, usage.output_tokens=3` → `AIReply("Namaste!", 12, 3)`.
  - `test_claude_sends_low_effort`: the stub client records kwargs → `output_config == {"effort": "low"}` and `max_tokens == 4096`.
  - `test_claude_failure_keeps_usage`: stop_reason `max_tokens` with usage 10/4096 → `AIFailed` with `input_tokens == 10`, `output_tokens == 4096`, `str(error) == "max_tokens"`.
  - `test_groq_reports_usage`: stub `usage.prompt_tokens=7, usage.completion_tokens=2` → 7/2; `usage=None` → 0/0; `finish_reason="length"` keeps the usage on `AIFailed`.
  - Update the existing assertions that compare `.reply(...)` to a str to compare `.text`; add `usage` to `_response()` and `StubCompletions`.
- [ ] **Step 2: Run** `wsl --cd "C:\Books\DataSense Community\Seva Desk\backend" -e bash -lc "uv run pytest tests/unit/test_agent_ai.py -q"` — Expected: FAIL (`AIReply` not defined).
- [ ] **Step 3: Implement.** Claude: read `response.usage` FIRST, then the stop_reason checks raise `AIFailed(reason, in, out)`; pass `output_config={"effort": "low"}`. Groq: `response.usage.prompt_tokens / completion_tokens`, 0 when `usage` is None, read before the checks. Fake: word counts (deterministic, no network). `reply.py`: `ai.reply(...).text.strip()`. Integration-test fake AIs return `AIReply(text, 0, 0)`.
- [ ] **Step 4: Run** unit tests + `tests/integration/test_agent_reply.py tests/integration/test_agent_fallback.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(agent): the AI port returns token usage with the reply`.

**Checkpoint (CORE):** explain why the port, not each caller, carries usage — and why a failed call must still carry it.

---

### Task 2: Langfuse records every AI call, masked — CORE

**Files:**
- Create: `backend/app/modules/agent/pricing.py`, `backend/app/modules/agent/llm_trace.py`
- Modify: `backend/app/core/settings.py` (`langfuse_public_key: str | None`, `langfuse_secret_key: SecretStr | None`, `langfuse_base_url: str | None`)
- Modify: `backend/app/modules/agent/reply.py` (call `traced_reply` instead of `ai.reply`)
- Modify: `backend/app/worker.py` (startup: `get_langfuse()` after `get_ai()`; shutdown: `get_langfuse().flush()` before `flush_telemetry()`)
- Modify: `backend/tests/unit/test_otel_only.py` (`"langfuse"` in `ALLOWED`) + a narrow rule test
- Modify: `backend/tests/conftest.py` (autouse: delete `LANGFUSE_*` env, `get_langfuse.cache_clear()`)
- Test: `backend/tests/unit/test_agent_pricing.py`, `backend/tests/unit/test_agent_llm_trace.py`, `backend/tests/integration/test_agent_trace_privacy.py`

**Interfaces:**
- `pricing.PRICES_PER_MILLION: dict[str, tuple[float, float]]`; `pricing.cost_usd(model_id, input_tokens, output_tokens) -> float`.
- `llm_trace.make_langfuse(public_key: str | None, secret_key: str | None, base_url: str | None = None, span_exporter: SpanExporter | None = None) -> Langfuse` — its own `TracerProvider(resource service.name="sevadesk-worker")`; `mask=` a wrapper `lambda *, data, **_: mask(data)`; `tracing_enabled=False` when the public key is None or blank (Langfuse itself only checks `None`, and would read env on its own).
- `llm_trace.get_langfuse() -> Langfuse` (`@lru_cache`, builds from `get_settings()`).
- `llm_trace.traced_reply(ai, prompt_version, system, turns, timeout_seconds, langfuse=None) -> AIReply` — raises `AIFailed` like `ai.reply`.

- [ ] **Step 1: Write the failing tests.**
  - `test_otel_only.py`: add `test_only_llm_trace_imports_langfuse` (AST scan: only `app/modules/agent/llm_trace.py` imports `langfuse`). Red until Step 3 adds `"langfuse"` to `ALLOWED` and the module.
  - `test_agent_pricing.py`: `cost_usd("claude-haiku-5-5", 1_000_000, 1_000_000) == approx(0.60)`; `cost_usd("claude-sonnet-5-5", 2_000, 1_000) == approx(0.014)`; `cost_usd("fake", 10, 10) == 0.0`.
  - `test_agent_llm_trace.py` — one fixture builds `make_langfuse(public_key="pk-test", secret_key="sk-test", span_exporter=InMemorySpanExporter())` and at teardown calls `langfuse.shutdown()` + `LangfuseResourceManager.reset()` (Langfuse keeps one shared client per public key; without the reset the next test gets the old exporter). After each call `langfuse.flush()`; find the generation in `exporter.get_finished_spans()`:
    - `test_generation_records_model_version_usage_cost`: stub AI `model_id="claude-haiku-5-5"` → `AIReply("hi", 1000, 200)` → attributes `langfuse.observation.model.name == "claude-haiku-5-5"`, `langfuse.version == "reply.v1"`, usage_details JSON input 1000 / output 200, cost_details total `0.0002`.
    - `test_generation_input_is_masked`: Customer turn `"call me on 98765 43210"` → no attribute value contains `98765`; the input contains `[PHONE]`.
    - `test_generation_joins_the_current_trace`: parent span on a separate test `TracerProvider` → generation `trace_id` equals the parent's.
    - `test_failed_call_is_recorded_as_error`: stub raises `AIFailed("timeout", 50, 0) from RuntimeError("Customer said 98765 43210")` → `traced_reply` re-raises `AIFailed`; level `ERROR`; usage input 50; NO span event, status description, or attribute contains `98765` or `Customer said`.
    - `test_traced_reply_works_with_langfuse_off` and `test_blank_key_means_off` (`public_key=""`) → returns the stub's `AIReply`, nothing exported.
    - `test_logs_cost_without_text` (caplog): one `ai call finished` record with extras `model`, `prompt_version`, `input_tokens`, `output_tokens`, `cost_usd`, `latency_ms`, `outcome` (`ok` | `failed`); the Customer text appears in no record.
  - `tests/integration/test_agent_trace_privacy.py::test_message_text_never_reaches_tempo`: with the global `spans` SpanRecorder and Langfuse ON (test key + in-memory exporter, patched into `get_langfuse`), a Customer sends `"call me on 98765 43210"` and the reply job runs → no globally recorded span has a `langfuse.*` attribute, and no attribute/event holds `98765`.
- [ ] **Step 2: Run** `uv run pytest tests/unit/test_otel_only.py tests/unit/test_agent_pricing.py tests/unit/test_agent_llm_trace.py -q` (WSL) — Expected: FAIL.
- [ ] **Step 3: Implement** `pricing.py`, the settings, `llm_trace.py`, `ALLOWED += "langfuse"`, the autouse env-clean fixture. `traced_reply`:
  ```python
  failure = None
  with langfuse.start_as_current_observation(as_type="generation", name="agent_reply", model=ai.model_id,
                                             version=prompt_version, input=...) as generation:
      try:
          result = ai.reply(...)
          generation.update(output=result.text, usage_details=..., cost_details=...)
      except AIFailed as error:
          # Caught INSIDE the block: if it left the block, OTel would record the exception with its
          # chained cause — the provider's raw text — in a span event, which mask does not cover.
          failure = error
          generation.update(level="ERROR", status_message=str(error), usage_details=..., cost_details=...)
  _log_call(...)   # AFTER the block: the log's trace_id/span_id point at the job span (in Tempo)
  if failure is not None:
      raise failure
  return result
  ```
  Comment why Langfuse has its own TracerProvider (text must not reach Grafana; the parent comes from the OTel context). Never set `LANGFUSE_DEBUG` (it logs whole spans into Loki).
- [ ] **Step 4: Wire it in.** `reply._answer_locked` calls `traced_reply(ai, REPLY_PROMPT.version, system, _turns(history), timeout_seconds=time_left)`. Worker startup/shutdown as above.
- [ ] **Step 5: Run** the new unit tests + `tests/integration/test_agent_trace_privacy.py tests/integration/test_agent_reply.py` — Expected: PASS.
- [ ] **Step 6: Commit** `feat(agent): Langfuse records each AI call with model, prompt version, tokens, cost, latency (masked)`.

**Checkpoint (CORE):** explain how one span can live in two tools' views (same trace id, two providers), and what masking covers and misses.

---

### Task 3: The daily cap per Business — CORE

**Files:**
- Create: `backend/app/modules/agent/cap.py`
- Modify: `backend/app/core/settings.py` (`agent_daily_cap: PositiveInt = 200`)
- Modify: `backend/app/modules/agent/reply.py` (`_answer_locked` gets `business_id`; cap check before the AI call; reasons `daily_cap`, `cap_unavailable`; docstring at ~line 102 lists them)
- Modify: `backend/app/modules/inbox/service.py` (`HANDOFF_STARTED_TEXT`; `save_fallback_reply` picks it for `reason == "daily_cap"`; docstring ~line 181 lists both new reasons)
- Test: `backend/tests/integration/test_agent_cap.py`

**Interfaces:**
- `cap.cap_key(business_id: uuid.UUID, day: date) -> str` → `f"cap:{business_id}:{day.isoformat()}"`.
- `cap.take_ai_call(business_id: uuid.UUID, today: date | None = None) -> bool` — `today` defaults to the UTC date; `INCR` and `EXPIRE(key, CAP_TTL_SECONDS, nx=True)` in one transaction pipeline; returns `count <= cap`. Raises `redis.exceptions.RedisError` (caller decides).
- `CAP_TTL_SECONDS = 2 * 24 * 3600`.
- `inbox.service.HANDOFF_STARTED_TEXT = "Connecting you to the team. Someone will reply here."`

- [ ] **Step 1: Write the failing tests** in `tests/integration/test_agent_cap.py` (real Redis from the fixtures; monkeypatch `agent_daily_cap` to 2):
  - `test_cap_key_shape`; `test_cap_allows_up_to_cap_then_refuses` (`True, True, False`); `test_cap_counts_each_business_alone`; `test_cap_resets_on_a_new_day`; `test_cap_key_gets_a_ttl` (`0 < ttl <= CAP_TTL_SECONDS`).
  - `test_over_cap_hands_off_with_handoff_copy`: counter at the cap, a Customer Message, `reply.answer(...)` with a `FakeAI` → the AI is not called, newest Message is `system` with body exactly `HANDOFF_STARTED_TEXT`, state `handoff`, `"cap"` not in the body.
  - `test_redis_down_fails_closed`: `take_ai_call` patched to raise `redis.exceptions.ConnectionError` → the AI is not called, newest Message body is `AGENT_FALLBACK_TEXT`, state `handoff`.
  - `test_under_cap_reply_counts_one`: a normal reply → the counter value is 1.
- [ ] **Step 2: Run** `uv run pytest tests/integration/test_agent_cap.py -q` (WSL, Docker running) — Expected: FAIL.
- [ ] **Step 3: Implement.** In `_answer_locked` the order is: read history → deadline check (no cost if skipped) → `try: allowed = take_ai_call(business_id) except RedisError: return "cap_unavailable"` → `if not allowed: return "daily_cap"` → recompute `time_left` (INCR can take up to 2 s) and re-check `MIN_AI_SECONDS` → `traced_reply`. No extra log line: `save_fallback_reply` already logs the reason.
- [ ] **Step 4: Run** `tests/integration/test_agent_cap.py tests/integration/test_agent_reply.py tests/integration/test_agent_fallback.py tests/integration/test_inbox_service.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(agent): daily AI-call cap per Business; over the cap the chat hands off`.

**Checkpoint (CORE):** explain why INCR-then-compare is safe with 10 jobs at once, and read-then-INCR is not; and why Redis down means "no AI call".

---

### Task 4: Config, demo AI, and the cost alert — STANDARD

> **Superseded in part (user decision 2026-12-02):** the demo runs Groq (`llama-3.3-70b-versatile`, `GROQ_API_KEY`), not Claude Haiku 5.5. The Claude lines below are the original plan; the code follows the Groq decision (see Global Constraints, Demo worker).

**Files:**
- Modify: `infra/compose/docker-compose.yml` + `infra/compose/.env.example` (worker: `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` as `${VAR:-}`, `AGENT_DAILY_CAP: ${AGENT_DAILY_CAP:-200}`)
- Modify: `infra/demo/docker-compose.yml` (worker: `AI_PROVIDER: claude`, `AI_MODEL: claude-haiku-5-5`, `ANTHROPIC_API_KEY: ${ANTHROPIC_API_KEY:?set in .env}`, `LANGFUSE_PUBLIC_KEY`/`LANGFUSE_SECRET_KEY` with `:?`, `LANGFUSE_BASE_URL`, `AGENT_DAILY_CAP: 200`; remove the "fake until 6.3" comments) + `infra/demo/.env.example` (new keys, empty, one comment each)
- Modify: `backend/tests/unit/test_demo_compose.py` (`SECRET_KEYS` + new assertions)
- Create: `infra/grafana/agent-cost-alert.md` — LogQL over the worker's `ai call finished` lines, sum of `cost_usd` over 24 h, fires above `0.25` USD; steps to create it in Grafana Cloud (Alerting → New alert rule); how to test it once (threshold 0, send one message, see it fire, set it back).

- [ ] **Step 1: Red tests** in `test_demo_compose.py`: worker env has `AI_PROVIDER: claude` and `AI_MODEL: claude-haiku-5-5`; `ANTHROPIC_API_KEY`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` use `:?`; no "fake until 6.3" text; the new secrets are empty in `.env.example`. Run — FAIL.
- [ ] **Step 2:** Edit the files. Run the compose tests — PASS. Then `docker compose -f infra/compose/docker-compose.yml config -q` and `docker compose -f infra/demo/docker-compose.yml config -q` (dummy values) — no errors.
- [ ] **Step 3: Live checks (local).** With Langfuse keys: send one Chat message (Groq or fake), see one generation in Langfuse with model, version, tokens, cost, and the same trace id as the Tempo trace. In Grafana Explore, find the real field name of `cost_usd` on the OTLP log line and write the working query into `agent-cost-alert.md`. One-off smoke call to real `claude-haiku-5-5` (user runs it with their key; no key is printed): the reply is short text, `stop_reason == "end_turn"`, usage is non-zero.
- [ ] **Step 4: Commit** `chore(infra): Langfuse and cap env; demo worker runs Claude Haiku 5.5; agent cost alert rule`.

**Before merge (user actions, not code):** put `GROQ_API_KEY` and the `LANGFUSE_*` keys in `/opt/sevadesk/.env` on the demo server (`infra/demo/README.md` step 6b; without them `docker compose up` refuses to start: `:?`); no Anthropic spend limit is needed while the demo runs Groq; set Langfuse data retention to 30 days; create the Grafana alert from `infra/grafana/agent-cost-alert.md`.

---

### Task 5: Full check and docs

- [ ] Run the full backend suite in WSL, `ruff check`, `ruff format --check`, import-linter, as CI does; run the evals (`uv run --project backend python -m evals.runner`) — unchanged.
- [ ] `docs/learning/gaps.md`: the free-text address limit (user decision above). `docs/learning/glossary.md`: Langfuse, generation, daily cap, UTC day, fail closed. (No `architecture-map.md` edit: that happens at the last story of the epic, after-story.md §7.)
- [ ] Opus whole-branch review; fix findings.
- [ ] After-story steps (`docs/agents/after-story.md`, incl. `docs/learning/6-3.md`). Set sprint-status `6-3` to `done` on the branch (main is protected). PR body names the address limit; close the story's GitHub issue on merge.
