# Story 6.1: The Agent replies in the background — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (CLAUDE.md: every story is built natively in this session). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Customer Message in an `agent` Conversation gets an AI reply, made by a background job, without slowing the send.

**Architecture:** The send route saves the Message, then (after commit) enqueues `agent_reply` with key `<conversation_id>:<seq>`. The worker takes a Redis lock per Conversation, reads the history in one short transaction, calls the AI through the AI port (no transaction open), then saves the reply in a second short transaction only if the Conversation is still `agent` and no newer Customer Message exists. Conversation rules stay in `inbox` (two new front doors); the new `agent` module owns the AI port, adapters, prompt, and the job body. The poll snapshot gets a derived `reply_pending`; the Chat Page polls faster and shows a typing indicator while it is true.

**Tech Stack:** FastAPI, SQLAlchemy 2.1, SAQ, redis-py, `anthropic` SDK (Claude adapter), `openai` SDK (Groq adapter, dev only), pytest + Testcontainers, Next.js + Vitest.

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 6.1" (lines 1028–1066). Design rules: `ARCHITECTURE-SPINE.md` AD-3, AD-7, AD-11, AD-12, AD-13, AD-15.

**Plan review (Opus, 2026-11-30):** 19 findings, all folded in below (lock timing, demo compose merge, demo provider, first-message dots, poll abort limit, Inbox poll rate, give-back, broken callers/tests, test queue, staging env, empty text, timing tests, poll read order, tenant scope, repository reads, effort param, dedupe wording, OpenAPI drift).

## Global Constraints

- Only adapter files import `anthropic` or `openai` (AR-16, NFR-9).
- Provider and exact model id come from env vars: `AI_PROVIDER` (`claude` | `groq` | `fake`), `AI_MODEL` (AR-24).
- The Groq adapter refuses to start unless `APP_ENV` is `local` or `dev`. A missing `APP_ENV` counts as "not allowed" (AR-16, NFR-7).
- `FakeAI` serves all tests; no test calls a real provider or the real SAQ queue.
- Prompt is a versioned file in `app/modules/agent/prompts/` (AR-17).
- Job key `<conversation_id>:<seq>`; job carries `business_id`, `conversation_id`, `seq`, `traceparent`, `request_id` (AR-12).
- Redis lock per Conversation, TTL 30 s. A waiting job waits LONGER than the TTL (35 s), so it always gets the lock once a dead holder's TTL ends (AR-12).
- No AI call and no enqueue inside an open transaction (AR-4).
- Save the reply only in `agent` state and only if no newer Customer Message exists (AR-12, FR-21).
- Reply bubble label: "SevaDesk assistant" (UX-DR7; already in `ChatBubble.tsx`).
- `reply_pending` is derived, never stored: state is `agent` and newest Customer seq > newest non-Customer seq (AR-12).
- Chat Page polls every 1.5 s while pending (spec: 1–2 s), 5 s otherwise; each poll may still take up to 5 s before it is aborted. Three dots after 1 s; "Still working…" after 10 s (UX-DR22). The Inbox keeps 5 s.
- No phone number, Message text, or provider error text in logs: log the error class only (AD-13).
- Demo and staging run `AI_PROVIDER=fake` until Story 6.3 adds the daily cost cap (NFR-7). Model ids for later (AR-24) are written in the `.env.example` files.
- Out of scope (later stories): 9 s turn deadline, FR-22 fallback message, aborted-job handler (6.2); Langfuse + daily cap (6.3); tools (6.4+).

## Review Focus

1. The AI returns empty or blank text, or a refusal → save nothing, log `agent reply failed` + error class (no IntegrityError on `body_not_empty`). Task 3.
2. The same job runs twice (retry, re-enqueue after the first job finished: SAQ dedupes a key only while the job is unfinished) → still one reply; the database check in `agent_history` / `save_agent_reply` is the real guard. Task 3.
3. A lock holder dies → its TTL frees the lock after 30 s and the waiting job (35 s wait) then answers. Task 3.
4. Give-back with unanswered Customer Messages → a job is enqueued, so the chat is not left "pending" forever. Task 2.
5. First Message of a new chat (snapshot is `null` before it) → the page still counts its own send as pending and shows the dots. Task 4.

---

### Task 1 (CORE): The AI port, three adapters, provider choice, and the prompt

**Files:**
- Create: `backend/app/modules/agent/__init__.py`, `ai.py`, `adapters/__init__.py`, `adapters/claude.py`, `adapters/groq.py`, `adapters/fake.py`, `prompts/reply.v1.md`, `prompts.py`
- Modify: `backend/app/core/settings.py` (4 fields), `backend/pyproject.toml` (deps; import-linter: `app.modules.agent` on top of the layers; contract "agent uses inbox/business only through front doors")
- Test: `backend/tests/unit/test_agent_ai.py`, `backend/tests/unit/test_agent_prompts.py`

**Interfaces:**
- `ai.py`:
  - `@dataclass(frozen=True) class Turn: role: Literal["customer", "business"]; text: str`
  - `class AIModel(Protocol): model_id: str; def reply(self, system: str, turns: list[Turn]) -> str`
  - `class AIFailed(RuntimeError)`, `class AIConfigError(RuntimeError)`
  - `def as_chat(turns) -> list[Turn]` — drops leading `business` turns, merges neighbours with the same role (`"\n"`).
  - `AI_TIMEOUT_SECONDS = 15` (one total limit, see adapters), `AI_MAX_TOKENS = 1024`
  - `@lru_cache def get_ai() -> AIModel` — from `Settings.ai_provider` / `ai_model`; missing → `AIConfigError`.
- `adapters/fake.py`: `FakeAI(delay_seconds: float = 0.0, on_reply: Callable[[], None] | None = None)`, `model_id = "fake"`. `reply`: call `on_reply` (a test hook that runs BETWEEN the two transactions), sleep, return `"Fake reply: " + " | ".join(<customer turns after the last business turn>)`.
- `adapters/claude.py`: `ClaudeAI(model_id, client=None)`. Default client `anthropic.Anthropic(max_retries=0, timeout=anthropic.Timeout(AI_TIMEOUT_SECONDS, connect=2.0))`. `messages.create(model, max_tokens, system, messages=[{"role": "user"|"assistant", "content": text}])` — no `output_config` (not every model takes effort). Joins `text` blocks. Refusal, blank text, or `anthropic.APIError` → `AIFailed`.
- `adapters/groq.py`: `GroqAI(model_id, client=None)`; first line of `__init__`: `app_env not in {"local", "dev"}` → `AIConfigError`. Default client `openai.OpenAI(api_key=groq_api_key, base_url="https://api.groq.com/openai/v1", max_retries=0, timeout=AI_TIMEOUT_SECONDS)`. Errors / blank → `AIFailed`.
- `prompts.py`: `Prompt(version: str, template: str)` with `render(business_name) -> str`; `REPLY_PROMPT` from `prompts/reply.v1.md`, `version == "reply.v1"`.
- `settings.py`: `app_env: str | None = None`, `ai_provider: Literal["claude", "groq", "fake"] | None = None`, `ai_model: str | None = None`, `groq_api_key: SecretStr | None = None`.

`reply.v1.md` says: you are the assistant of `{business_name}`; reply in the language and script of the Customer's last Message (English; Hindi in Devanagari; Hinglish in Roman script); 1–3 short sentences; never state a Price, a time, or a promise (the team confirms these).

- [ ] **Step 1:** In WSL `uv add anthropic==2.3.0 openai==3.42.0` (both exist on PyPI).
- [ ] **Step 2: Failing tests** (`test_agent_ai.py`): `test_fake_ai_answers_all_customer_turns_since_last_reply`; `test_fake_ai_calls_on_reply_hook`; `test_as_chat_drops_leading_business_and_merges_neighbours`; `test_get_ai_needs_provider_and_model` (param); `test_get_ai_picks_fake`; `test_groq_refuses_outside_local_and_dev` (unset / demo / staging refuse; local / dev build with a stub client); `test_claude_sends_system_and_chat_turns` (stub client: `model`, `system`, `max_tokens == 1024`, roles `["user", "assistant", "user"]`, no `output_config`); `test_claude_refusal_blank_or_api_error_fails` (param); `test_only_adapters_import_provider_sdks` (scan `app/**/*.py`). `test_agent_prompts.py`: version, rendered name, language rule words `Devanagari` and `Roman`. Env-changing tests clear `get_settings` and `get_ai` caches.
- [ ] **Step 3:** Run → FAIL. `MSYS_NO_PATHCONV=1 wsl --cd ".../backend" -- bash -lc "uv run pytest tests/unit/test_agent_ai.py tests/unit/test_agent_prompts.py -q"`
- [ ] **Step 4:** Implement. **Step 5:** Run → PASS; `ruff check .`, `lint-imports`.
- [ ] **Step 6:** Commit `feat(agent): AI port with Claude, Groq and Fake adapters, and the versioned reply prompt`. **Checkpoint.**

---

### Task 2 (CORE): inbox front doors, `reply_pending`, and the enqueue after commit

**Files:**
- Modify: `inbox/repository.py` (`newest_seqs`, `last_messages`), `inbox/service.py`, `inbox/poll.py`, `inbox/schemas.py` (`ChatSnapshot.reply_pending: bool = False`), `inbox/router.py` (send + give-back take `BackgroundTasks`), `core/jobs.py`, `business/service.py` (`business_name`)
- Modify (callers/tests that break): `tests/integration/test_inbox_service.py:26,241` (new return shape); exact snapshot checks `test_chat_poll.py:47`, `test_inbox_reply.py:233,257`, `test_tenant_isolation.py:328,361`
- Modify: `tests/integration/conftest.py` — autouse fixture: `monkeypatch.setattr(jobs, "get_queue", lambda: queue)` with a recording `FakeQueue` (moved from `test_trace_job.py`, exposed as fixture `job_queue`). `test_enqueued_job_round_trips_through_valkey` keeps the real queue by calling `get_queue.__wrapped__` or un-patching.
- Regenerate in THIS task (CI drift check): `frontend/openapi.json` (`uv run python -m app.export_openapi ../frontend/openapi.json`) and `src/api/schema.d.ts` (`npm run gen:api`).
- Test: `backend/tests/integration/test_agent_enqueue.py`, extend `test_chat_poll.py`

**Interfaces:**
- `repository.py`: `NewestSeqs(NamedTuple): customer: int; reply: int`; `MessageRepository.newest_seqs(conversation_id) -> NewestSeqs` — ONE query built from `self._select().with_only_columns(...)` (keeps the AD-3 filter), `coalesce(max(seq) FILTER (...), 0)` twice. `MessageRepository.last_messages(conversation_id, limit) -> list[Message]` — newest `limit` by seq desc, returned oldest first.
- `core/jobs.py`: `AGENT_REPLY_JOB = "agent_reply"`, `AGENT_REPLY_TIMEOUT_SECONDS = 75` (35 s lock wait + 15 s AI + margin).
- `service.py`:
  - `def reply_pending(state: str, seqs: NewestSeqs) -> bool` — the ONE rule.
  - `ReplyJob(business_id, conversation_id, seq)` frozen dataclass; `enqueue_kwargs() -> dict` = `{"key": f"{conversation_id}:{seq}", "timeout": AGENT_REPLY_TIMEOUT_SECONDS, "business_id": str, "conversation_id": str, "seq": int}`.
  - `receive_message(...) -> tuple[MessageOut, ReplyJob | None]` — job when state is `agent` (a retry too: the job finds "already answered").
  - `give_back(...) -> tuple[ConversationStateOut, ReplyJob | None]` — job when, after `end_handoff`, `reply_pending` is true (`seq` = newest Customer seq).
  - `HISTORY_LIMIT = 30`; `agent_history(session, conversation_id, upto_seq) -> list[MessageOut] | None` — `None` if missing, not pending, or `seqs.customer != upto_seq`.
  - `save_agent_reply(session, conversation_id, upto_seq, body) -> MessageOut | None` — `ConversationRepository.lock`, re-read `newest_seqs`, same checks, then `_append(Message(author_type="agent", body=body, lang=detect_lang(body)))`.
- `poll.py`: in `poll_conversation`, read `newest_seqs` BEFORE `list_after` (a reply committed in between then shows next poll, never "not pending" without the reply).
- `router.py`: `if job: background_tasks.add_task(enqueue, AGENT_REPLY_JOB, **job.enqueue_kwargs(), **job_context())` in `send_chat_message` and `give_back_conversation`.

- [ ] **Step 1: Failing tests** (`test_agent_enqueue.py`): `test_send_enqueues_agent_reply_after_commit` (key `f"{conversation_id}:1"`, seq 1, business_id, traceparent, timeout 75); `test_send_in_handoff_enqueues_nothing`; `test_failed_send_enqueues_nothing`; `test_give_back_with_unanswered_message_enqueues` (take over → Customer sends → give back → job with that seq); `test_give_back_with_nothing_pending_enqueues_nothing`. `test_chat_poll.py`: `test_snapshot_reply_pending` (send → true; `save_agent_reply` → false; take-over → false).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement, fix listed callers/tests, regenerate OpenAPI + TS types.
- [ ] **Step 4:** Run → PASS: new tests + `test_chat_messages.py`, `test_inbox_service.py`, `test_inbox_reply.py`, `test_chat_poll.py`, `test_trace_job.py`, `pytest -m isolation`. Frontend `npm run typecheck` (the TS fixtures get `reply_pending` only where needed; it is optional in the generated type because it has a default — check `useLiveThread.ts:92`).
- [ ] **Step 5:** Commit `feat(inbox): enqueue agent_reply after a send or give-back; derived reply_pending`. **Checkpoint.**

---

### Task 3 (CORE): the `agent_reply` job, the lock, and the concurrency test

**Files:**
- Create: `backend/app/modules/agent/reply.py`
- Modify: `backend/app/worker.py` (register `agent_reply`; `startup` calls `get_ai()` to fail fast)
- Modify: `infra/compose/docker-compose.yml` + `.env.example` (worker: `APP_ENV: local`, `AI_PROVIDER: ${AI_PROVIDER:-fake}`, `AI_MODEL: ${AI_MODEL:-fake}`, `GROQ_API_KEY: ${GROQ_API_KEY:-}`, `ANTHROPIC_API_KEY: ${ANTHROPIC_API_KEY:-}`)
- Modify: `infra/demo/docker-compose.yml` — anchor the env map (`environment: &backend_env`), worker `environment: { <<: *backend_env, APP_ENV: demo, AI_PROVIDER: fake, AI_MODEL: fake }` (a YAML merge is shallow: a plain `environment:` would drop `DATABASE_URL`). `infra/demo/.env.example`: comment the Claude model id for after 6.3.
- Modify: `infra/terraform/staging/app.tf` `backend_environment`: add `APP_ENV=staging`, `AI_PROVIDER=fake`, `AI_MODEL=fake`.
- Test: `backend/tests/integration/test_agent_reply.py`

**Interfaces:**
- `reply.py`: `LOCK_TTL_SECONDS = 30`, `LOCK_WAIT_SECONDS = 35` (read at call time, not as a default arg); `lock_key(business_id, conversation_id)` → `f"agent_lock:{business_id}:{conversation_id}"`; `answer(business_id, conversation_id, seq, ai) -> MessageOut | None`, the job body, owner of its transactions (AD-15):
  1. Redis lock (`timeout=LOCK_TTL_SECONDS`, `blocking_timeout=LOCK_WAIT_SECONDS`); not acquired → log `agent lock busy`, return `None`.
  2. ONE `tenant_scope(business_id)` around steps 2–4 (the version bump reads it). Transaction 1: `agent_history` + `business_name`; `None` → return.
  3. No transaction: `ai.reply(...)` (`customer` → `Turn("customer")`, others → `Turn("business")`). `AIFailed` or blank text → log `agent reply failed` with `error=<class name>`, return `None`.
  4. Transaction 2: `save_agent_reply`; `None` → log `agent reply dropped`.
  5. `finally`: release; `LockError` → log only.
- `worker.py`: `async def agent_reply(ctx, *, business_id: str, conversation_id: str, seq: int, traceparent=None, request_id=None)` → `job_span(...)` + `await asyncio.to_thread(reply.answer, UUID(...), UUID(...), seq, get_ai())`.

- [ ] **Step 1: Failing tests:** `test_reply_is_saved_and_labelled_agent`; `test_handoff_during_job_saves_nothing` (`FakeAI(on_reply=<owner take-over>)`, deterministic); `test_newer_message_during_job_drops_reply` (`on_reply` sends m2 → `None`; then `answer(seq=2)` covers both); `test_two_messages_one_second_apart_get_one_reply` (AR-23 real timing: thread A `FakeAI(delay_seconds=2)`, 1 s later m2 + thread B → exactly one agent Message with both bodies); `test_second_job_for_same_seq_saves_nothing`; `test_waiter_gets_lock_after_dead_holder_ttl` (take lock by hand with `timeout=0.5`, never release; `answer` succeeds); `test_lock_busy_gives_up` (monkeypatch `LOCK_WAIT_SECONDS = 0.2`, hold lock with long TTL → `None`); `test_ai_failure_or_blank_saves_nothing` (param: raises `AIFailed`; returns `""`; returns `"   "`) — no body text in logs; `test_worker_agent_reply_joins_the_trace`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement + infra edits. `docker compose -f infra/demo/docker-compose.yml config` with dummy env shows the worker keeps `DATABASE_URL`.
- [ ] **Step 4:** Run → PASS; the AR-23 test 3 times.
- [ ] **Step 5:** Manual: `docker compose up --build` in `infra/compose`; a Chat Page send gets a "SevaDesk assistant" `Fake reply: …` bubble.
- [ ] **Step 6:** Commit `feat(agent): agent_reply job with a per-Conversation lock; one reply for close Messages`. **Checkpoint.**

---

### Task 4 (STANDARD): Chat Page polls faster and shows the typing indicator

**Files:**
- Modify: `frontend/src/api/usePoll.ts` (new option `timeoutMs`, default = `intervalMs`; the abort uses it)
- Modify: `frontend/src/lib/chatPoll.ts` (`replyPending`), `frontend/src/lib/useLiveThread.ts` (option `fastWhilePending?: boolean`, returns `replyPending`)
- Create: `frontend/src/components/TypingIndicator.tsx`
- Modify: `frontend/src/components/ChatPanel.tsx` (`fastWhilePending: true`; render the indicator)
- Test: `usePoll.test.ts`, `chatPoll.test.ts`, `TypingIndicator.test.tsx`; re-check `ChatPanel.test.tsx` and `useLiveThread.test.ts` timer tests.

**Interfaces:**
- `usePoll(poll, { enabled, intervalMs = 5000, timeoutMs = intervalMs })`.
- `useLiveThread`: `PENDING_POLL_MS = 1500`; with `fastWhilePending`, `usePoll(..., { intervalMs: replyPending ? 1500 : 5000, timeoutMs: 5000 })`. Inbox (`ConversationView`) does not set it: stays 5 s.
- `replyPending(data: ChatPollOut | null, sent: Sent[]): boolean` — true if `data.snapshot?.reply_pending`; or if the state is `agent` — where a `null` snapshot counts as `agent` (a new chat starts in `agent`) — and a `sent` item is `"sent"` with `message.seq` > the last polled seq. False in `handoff`/`closed`.
- `TypingIndicator({ pending })` — own timers, reset when `pending` is false: nothing before 1000 ms; dots bubble labelled "SevaDesk assistant" (`role="status"`, `aria-label="SevaDesk assistant is typing"`); "Still working…" from 10000 ms. No new libraries.

- [ ] **Step 1: Failing tests:** `usePoll`: a poll slower than `intervalMs` but within `timeoutMs` is not aborted. `replyPending`: snapshot true; own fresh send with snapshot false; own first send with `null` snapshot; polled seq caught up → false; `handoff` → false; `null` data → false. `TypingIndicator`: 999 ms nothing; 1000 ms dots; 10000 ms "Still working…"; `pending=false` clears.
- [ ] **Step 2:** Run → FAIL (PowerShell `npx vitest run ...`). **Step 3:** Implement.
- [ ] **Step 4:** Whole frontend suite, lint, typecheck, build → PASS; Chat Page first load ≤ 200 KB.
- [ ] **Step 5:** Commit `feat(chat): fast polls and a typing indicator while the Agent replies`.

---

### Task 5: Finish

- [ ] Full backend suite alone in WSL (~11 min), `ruff`, `lint-imports`, coverage ≥ 80%.
- [ ] `sprint-status.yaml`: `6-1-...: done`, `epic-6: in-progress`.
- [ ] Whole-branch review by one Opus subagent; then `docs/agents/after-story.md`.
