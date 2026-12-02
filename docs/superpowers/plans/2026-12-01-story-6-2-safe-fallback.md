# Story 6.2: Safe Fallback When the AI Fails — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (this project's rule: native build, checkpoint after each CORE task, one Opus whole-branch review at the end). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Customer is never left on "Still working…": while a worker runs, every owed reply ends in an Agent Message or the FR-22 message plus a Handoff, within 30 s.

**Architecture:** One inbox front-door function, `save_fallback_reply`, writes the FR-22 message and calls `start_handoff`, under the Conversation row lock and the same "may the Agent answer?" check as a real reply. Three callers use it: (1) the reply job itself, when the AI fails, the turn deadline passes, or the Conversation lock stays busy; (2) a **guard job** that SAQ runs 25 s after each enqueue, which catches a crashed worker and a SAQ timeout; (3) the send's background task, when the `agent_reply` enqueue itself fails. Because every caller goes through the same check, a second fallback (or a fallback after a real reply) saves nothing.

**Tech Stack:** Python 3.14, FastAPI, SQLAlchemy 2.1 (sync), SAQ 0.26.5, redis-py locks, anthropic + openai SDKs (per-request `timeout=`), pytest + testcontainers.

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 6.2: Safe fallback when the AI fails" (line 1068). Rules: AR-12 (line 109), AR-15 (line 112), FR-22 (line 56), NFR-3 (line 80). Architecture: `ARCHITECTURE-SPINE.md` AD-3 line 73, AD-7 lines 102–103, idle-cost guard line 309.

**Plan review:** an Opus critique (2026-12-02) found 11 gaps; all are folded in below (marked `[G1]`…`[G11]`).

## Global Constraints

- FR-22 text, exactly: `We got your message. The team will reply soon.`
- A failed AI call is **not retried** (adapters keep `max_retries=0`).
- Every pending reply ends within **30 s while a worker is running** (AR-12) `[G9]`.
- The fallback Message has `author_type="system"`, `lang="en"`. The Chat Page shows it on the left with no label; no frontend change (the page hides "Still working…" from the poll's `reply_pending` and `conversation_state`).
- The Conversation goes to Handoff only through `inbox_service.start_handoff` (AD-10; a unit test guards this).
- Idle-cost guard (AD-7 line 309): **no periodic Postgres scan**. Postgres is touched only when a Customer actually sent something.
- Logs and span events never hold Message text or provider error text (AD-13): class names, `seq`, reasons, and numbers only.
- Backend tests run in WSL: `wsl --cd "C:\Books\DataSense Community\Seva Desk\backend" -e bash -lc "uv run pytest <path> -q"` (Docker Desktop on).

## Design decisions (read before Task 1)

1. **Timing budget `[G1][G2]`** (decided with the user: the turn clock starts at lock acquire). All times in seconds:
   - `LOCK_WAIT_SECONDS = 10`, counted from SAQ's `job.started` (not from when the thread starts, because threads are scarce on the 1-vCPU demo).
   - `TURN_DEADLINE_SECONDS = 9`, counted from **getting the lock**. Each AI call gets only the time left.
   - `MIN_AI_SECONDS = 1`: less time left than this → no AI call (it would surely time out and may still be billed).
   - `AGENT_REPLY_TIMEOUT_SECONDS = 22` (SAQ hard stop): 10 + 9 + two short transactions + margin.
   - `AGENT_REPLY_GUARD_DELAY_SECONDS = 25`; SAQ moves due jobs every 1 s, so the guard's fallback lands before 30 s.
   - Why: if the 9 s counted from job start, a second quick Customer Message would lose its lock-wait time and often hand off a healthy chat. AD-7 is updated to "turn = from lock acquire".
2. **Guard job instead of an `after_process` hook.** SAQ 0.26.5 runs `after_process` on a timeout, but **not** when the worker process dies: a later sweep only marks the job `ABORTED` and calls no hook (`saq/queue/redis.py` `sweep`). A guard job, scheduled at enqueue time and stored in Valkey, runs on any live worker after a restart. It covers the timeout and the crash with one mechanism. The guard has `retries=3` `[G8]`: a rerun is safe, because the shared check saves at most one fallback.
3. **Give back replaces the old guard `[G3]`.** SAQ refuses a key that is still waiting (`_enqueue` checks the `incomplete` set). After "Give back", the old `guard:<cid>:<seq>` could fire in the middle of the new turn and hand the chat back to the team. So `_send_reply_job` first aborts any waiting guard with the same key (`queue.job(key)` → `queue.abort(job, "replaced")`; abort removes a scheduled job and frees its key), then enqueues the new one.
4. **Lock busy → fallback.** If the waiter gives up after 10 s, the holder will drop its reply (a newer Customer Message exists), so the waiter must write the fallback, or nobody answers.
5. **Lost enqueue → fallback now.** `core.jobs.enqueue` returns `True`/`False`. If the `agent_reply` enqueue fails, the background task writes the fallback directly in Postgres. Known limit `[G6]`: if Valkey is fully down, the after-commit version bump (`core/versions.py`) fails too, so an open page may keep "Still working…" until a reload or the next send. A send cannot reach this point with Valkey fully down (the rate limiter fails closed), so this path is for a short Valkey blip. Write this in the PR.
6. **One log line per fallback, with a reason `[G7]`:** `"agent fallback saved"`, `extra={"seq", "reason"}`, `reason` ∈ `ai_failed | deadline | lock_busy | guard | enqueue_lost`; plus a span event `agent.fallback` with the reason. Level WARNING for every reason (each one means the Customer got no AI answer). No text.
7. **Unexpected errors** (database down, Redis error) inside the job are **not** caught by the job. SAQ marks it failed; the guard writes the fallback.
8. **"At most 4 tool calls" is not built here.** There are no tools yet. Task 5 adds the cap to Story 6.4's criteria `[G10]`.
9. **A thread outlives a SAQ timeout.** `asyncio.to_thread` cannot be stopped; after SAQ cancels the job, the thread may still finish its AI call. That is safe only because `save_agent_reply` checks `_may_answer` under the row lock (the state is `handoff` by then). Say this in a comment in `worker.py`.

## Learning tags

| File | Tag |
|---|---|
| `backend/app/modules/inbox/service.py` (`save_fallback_reply`, `ReplyJob`) | CORE |
| `backend/app/modules/agent/reply.py` | CORE |
| `backend/app/modules/inbox/router.py` (`_send_reply_job`) | CORE |
| `backend/app/worker.py` | STANDARD |
| `backend/app/modules/agent/ai.py`, `adapters/*.py` | STANDARD |
| `backend/app/core/jobs.py` | STANDARD |
| `ARCHITECTURE-SPINE.md`, `epics.md`, `sprint-status.yaml` | BOILERPLATE |

## Review Focus

1. **The guard fires after the Agent already answered** → nothing saved, state stays `agent`. Test: Task 4 `test_guard_after_reply_saves_nothing`.
2. **A team member took over before the fallback** → no FR-22 message (FR-21). Test: Task 2 `test_fallback_during_handoff_saves_nothing`.
3. **The job's fallback, then the guard, for the same seq** → exactly one FR-22 message. Test: Task 2 `test_second_fallback_saves_nothing`.
4. **Give back while an old guard waits** → the old guard is gone; only the new one is scheduled. Test: Task 4 `test_give_back_replaces_the_waiting_guard`.
5. **Two quick messages with a slow (but working) AI** → one Agent reply, no fallback. Test: Task 3 `test_burst_with_slow_ai_gets_a_real_reply`.

---

### Task 1: The AI port takes a time limit per call (STANDARD)

**Files:**
- Modify: `backend/app/modules/agent/ai.py` (remove `AI_TIMEOUT_SECONDS`; change `AIModel.reply`)
- Modify: `backend/app/modules/agent/adapters/claude.py`, `groq.py`, `fake.py`
- Test: `backend/tests/unit/test_agent_ai.py` (update existing calls; add tests)

**Interfaces:**
- Produces: `AIModel.reply(self, system: str, turns: list[Turn], timeout_seconds: float) -> str`. Raises `AIFailed` on error, refusal, cut-off, blank, or timeout.
- Produces: `ai.CONNECT_SECONDS = 2.0`. Adapters pass `timeout=<SDK>.Timeout(timeout_seconds, connect=min(CONNECT_SECONDS, timeout_seconds))` per request (`anthropic.Timeout`, `openai.Timeout`) `[G5]`. Comment: httpx limits each phase, not the total, so the SAQ timeout and the guard are the hard backstop.
- Produces: `FakeAI.reply(...)`: if `delay_seconds > timeout_seconds`, sleeps `timeout_seconds` then raises `AIFailed("timeout")` (behaves like a real client cut off by its timeout).

- [ ] **Step 1: Write failing tests** in `test_agent_ai.py`:
  - `test_claude_passes_time_left_as_request_timeout`: a stub client records kwargs of `messages.create`; call `.reply("s", [Turn("customer","hi")], timeout_seconds=4.5)`; assert `kwargs["timeout"].read == 4.5` and `kwargs["timeout"].connect == 2.0`.
  - `test_claude_connect_limit_never_exceeds_time_left`: `timeout_seconds=1.2` → `connect == 1.2`.
  - `test_groq_passes_time_left_as_request_timeout`: same as the first, for `chat.completions.create` (set `APP_ENV=local` like the existing Groq tests).
  - `test_fake_ai_times_out_like_a_real_client`: `FakeAI(delay_seconds=1).reply("s", [...], timeout_seconds=0.1)` raises `AIFailed`; elapsed < 0.5 s.
  - Update every existing `.reply(system, turns)` call in unit tests and `StubAI.reply` in `tests/integration/test_agent_reply.py` to the new signature.
- [ ] **Step 2: Run** `uv run pytest tests/unit/test_agent_ai.py -q` → the new tests FAIL (`unexpected keyword argument 'timeout_seconds'`).
- [ ] **Step 3: Implement.** Client construction keeps `max_retries=0`. Update the `ai.py` header comment: the turn deadline lives in `agent/reply.py`.
- [ ] **Step 4: Run** `uv run pytest tests/unit -q` → PASS.
- [ ] **Step 5: Commit** `feat(agent): each AI call gets a time limit from the caller`.

---

### Task 2: `save_fallback_reply` — the FR-22 message plus Handoff (CORE) — CHECKPOINT

**Files:**
- Modify: `backend/app/modules/inbox/service.py` (Agent's-side section; header comment line 9)
- Test: Create `backend/tests/integration/test_agent_fallback.py`

**Interfaces:**
- Consumes: `_may_answer`, `_append`, `start_handoff` (all in `service.py`).
- Produces: `AGENT_FALLBACK_TEXT = "We got your message. The team will reply soon."`
- Produces: `save_fallback_reply(session: Session, conversation_id: uuid.UUID, upto_seq: int) -> MessageOut | None`. Takes the row lock (`ConversationRepository.lock`), checks `_may_answer(conversation, newest_seqs, upto_seq)`; if allowed, appends `Message(author_type="system", body=AGENT_FALLBACK_TEXT, lang="en")` via `_append`, then calls `start_handoff`; returns the saved Message. Otherwise returns `None` and changes nothing.

Tests reuse the `chat` fixture from `test_agent_reply.py` (move it to `tests/integration/conftest.py`, since both files need it). A helper `fallback(chat, seq)` opens `tenant_scope` + `Session(get_engine())` + `session.begin()` and calls `save_fallback_reply`.

- [ ] **Step 1: Write failing tests** (say the one-line behaviour before each):
  - `test_fallback_saves_fr22_message_and_starts_handoff`: send "one"; `fallback(chat, 1)` returns a Message with `author_type == "system"`, `body == "We got your message. The team will reply soon."`, `lang == "en"`, `seq == 2`; the Conversation state is `"handoff"`.
  - `test_fallback_during_handoff_saves_nothing`: send "one"; `take_over(...)`; `fallback(chat, 1) is None`; no `system` Message.
  - `test_second_fallback_saves_nothing`: `fallback(chat, 1)` twice → second is `None`; exactly one `system` Message.
  - `test_fallback_for_old_seq_saves_nothing`: send "one", "two"; `fallback(chat, 1) is None`; state still `"agent"`.
  - `test_poll_after_fallback_stops_still_working` `[G4]`: send "one"; `fallback(chat, 1)`; the chat poll snapshot (use the helper the chat-poll tests use) has `reply_pending is False`, `conversation_state == "handoff"`, and includes the `system` Message.
- [ ] **Step 2: Run** `uv run pytest tests/integration/test_agent_fallback.py -q` → FAIL (`save_fallback_reply` not defined).
- [ ] **Step 3: Implement** `save_fallback_reply` and `AGENT_FALLBACK_TEXT` as in Interfaces. Comment why it shares `_may_answer` with `save_agent_reply` (one rule, so a fallback never lands after a real reply, during a Handoff, or twice).
- [ ] **Step 4: Run** the file → PASS. Also run `tests/unit` (the "only start_handoff changes state" guard must still pass).
- [ ] **Step 5: Commit** `feat(inbox): save_fallback_reply writes the FR-22 message and starts a Handoff`.
- [ ] **CHECKPOINT:** stop. Ask the user one question about why the fallback uses the same check as a real reply.

---

### Task 3: The reply job: lock wait, turn deadline, fallback (CORE) — CHECKPOINT

**Files:**
- Modify: `backend/app/modules/agent/reply.py`
- Modify: `backend/app/worker.py` (`agent_reply` passes the job start time)
- Test: `backend/tests/integration/test_agent_reply.py`

**Interfaces:**
- Consumes: `AIModel.reply(..., timeout_seconds)` (Task 1); `inbox_service.save_fallback_reply` (Task 2).
- Produces in `reply.py`: `LOCK_WAIT_SECONDS = 10.0`, `TURN_DEADLINE_SECONDS = 9.0`, `MIN_AI_SECONDS = 1.0` (read at call time, so tests can shorten them).
- Produces: `answer(business_id, conversation_id, seq, ai, job_started_at: float) -> MessageOut | None`. `job_started_at` is epoch seconds (`time.time()` scale). Returns the saved Agent reply **or** the saved fallback, or `None` (not owed / dropped).
- Produces: `fallback_if_still_owed(business_id: uuid.UUID, conversation_id: uuid.UUID, seq: int, reason: str) -> MessageOut | None` — its own `tenant_scope` + transaction around `save_fallback_reply`; when it saves, logs WARNING `"agent fallback saved"` with `extra={"seq": seq, "reason": reason}` and adds span event `agent.fallback` `{"reason": reason}`.
- Worker: `agent_reply` passes `ctx["job"].started / 1000` as `job_started_at`.

Flow of `answer`:
step 0 `_still_owed` (unchanged) → `lock.acquire(blocking_timeout=max(0, job_started_at + LOCK_WAIT_SECONDS - time.time()))`; on failure log `"agent lock busy"` and `return fallback_if_still_owed(..., "lock_busy")` → `turn_deadline = time.monotonic() + TURN_DEADLINE_SECONDS` → transaction 1 (unchanged) → if time left `< MIN_AI_SECONDS`, fall back with `"deadline"` → `ai.reply(..., timeout_seconds=time left)`; on `AIFailed` log `"agent reply failed"` (as now) and fall back with `"ai_failed"` → transaction 2 (unchanged). The fallback runs while the lock is still held. Update the header comment steps and the `LOCK_TTL_SECONDS` comment (TTL 30 s stays above 10 + 9; a waiter that gives up writes the fallback, so nobody is left unanswered).

Test helper: `Chat.answer(seq, ai=None, started=None)` passes `started or time.time()`.

- [ ] **Step 1: Write failing tests** (say the one-line behaviour before each):
  - Change `test_ai_failure_or_blank_saves_nothing` → `test_ai_failure_or_blank_sends_fallback`: returns a Message with `author_type == "system"`; `agent_bodies() == []`; state `"handoff"`; a log record `"agent fallback saved"` with `reason == "ai_failed"`; `"9876543210" not in caplog.text`.
  - `test_ai_fails_but_newer_message_saves_no_fallback` `[G4]`: send "one"; AI stub sends "two" during the call and then raises `AIFailed`; `answer(1)` returns `None`; no `system` Message; state `"agent"` (the job for seq 2 owns the reply).
  - Change `test_lock_busy_gives_up` → `test_lock_busy_sends_fallback`: `LOCK_WAIT_SECONDS = 0.3`; hold the lock; `answer(1)` returns the `system` Message; reason `"lock_busy"`.
  - `test_lock_wait_counts_from_job_start` `[G2]`: hold the lock for 10 s; `answer(1, started=time.time() - LOCK_WAIT_SECONDS)` gives up at once (elapsed < 1 s) with the fallback.
  - `test_slow_ai_hits_deadline_and_falls_back`: `TURN_DEADLINE_SECONDS = 1.5`, `MIN_AI_SECONDS = 0.1`, `FakeAI(delay_seconds=5)`; returns the `system` Message; reason `"ai_failed"`; elapsed `< 2.5` s.
  - `test_no_time_left_skips_the_ai_call`: `TURN_DEADLINE_SECONDS = 0.05`; an AI stub that records calls; returns the `system` Message; the stub was never called; reason `"deadline"`.
  - `test_burst_with_slow_ai_gets_a_real_reply` `[G1]`: `TURN_DEADLINE_SECONDS = 2`, `LOCK_WAIT_SECONDS = 3`; job A with `FakeAI(delay_seconds=1.5)`; message 2 arrives 1 s in; job B waits for the lock and still gets a full turn: `agent_bodies() == ["Fake reply: one | two"]`, no `system` Message.
  - `test_superseded_job_does_not_wait_for_the_lock`: keep; also assert no `system` Message (an old job never falls back).
- [ ] **Step 2: Run** `uv run pytest tests/integration/test_agent_reply.py -q` → the new/changed tests FAIL.
- [ ] **Step 3: Implement** the flow above, and the `worker.agent_reply` change (with the Design-decision-9 comment).
- [ ] **Step 4: Run** the file → all PASS (including `test_two_messages_one_second_apart_get_one_reply` and `test_waiter_gets_lock_after_dead_holder_ttl`).
- [ ] **Step 5: Commit** `feat(agent): 10 s lock wait, 9 s turn from the lock; AI failure, timeout, or busy lock sends the FR-22 fallback`.
- [ ] **CHECKPOINT:** stop. Ask the user one question about the lock-busy case.

---

### Task 4: The guard job, give back, and the lost enqueue (CORE) — CHECKPOINT

**Files:**
- Modify: `backend/app/core/jobs.py` (`enqueue` returns `bool`; new job name and constants)
- Modify: `backend/app/modules/inbox/service.py` (`ReplyJob.guard_key`, `ReplyJob.guard_enqueue_kwargs`)
- Modify: `backend/app/modules/inbox/router.py` (`_enqueue_reply` → `_send_reply_job`)
- Modify: `backend/app/worker.py` (new `agent_reply_guard`, registered in `settings["functions"]`)
- Test: `backend/tests/integration/test_agent_fallback.py`, `backend/tests/integration/test_agent_enqueue.py`

**Interfaces:**
- Produces in `core/jobs.py`: `AGENT_REPLY_GUARD_JOB = "agent_reply_guard"`; `AGENT_REPLY_GUARD_DELAY_SECONDS = 25`; `AGENT_REPLY_GUARD_RETRIES = 3`; `async def enqueue(job_name: str, **kwargs) -> bool` — `True` if sent (a duplicate key also counts as sent: SAQ ignores it without an error), `False` after logging `"enqueue failed"`. Existing callers ignore the result.
- Produces in `service.py`: `ReplyJob.guard_key(self) -> str` → `f"guard:{conversation_id}:{seq}"`; `ReplyJob.guard_enqueue_kwargs(self) -> dict` → `{"key": guard_key, "scheduled": int(time.time()) + AGENT_REPLY_GUARD_DELAY_SECONDS, "retries": AGENT_REPLY_GUARD_RETRIES, "business_id": str, "conversation_id": str, "seq": int}`.
- Produces in `worker.py`: `async def agent_reply_guard(ctx, *, business_id: str, conversation_id: str, seq: int, traceparent=None, request_id=None) -> None` — `job_span("agent_reply_guard", ...)`, then `asyncio.to_thread(reply.fallback_if_still_owed, UUID(business_id), UUID(conversation_id), seq, "guard")`. No queue-wait log here `[G11]`.
- Produces in `router.py`: `_enqueue_reply` adds ONE background task `_send_reply_job(job, context)` that:
  1. aborts a waiting guard with `job.guard_key()` (`get_queue().job(key)`; if found and not finished, `get_queue().abort(found, "replaced")`) `[G3]`; errors here are logged and ignored;
  2. enqueues `AGENT_REPLY_JOB`;
  3. enqueues `AGENT_REPLY_GUARD_JOB`;
  4. if step 2 returned `False`, runs in a thread a fresh `tenant_scope(job.business_id)` + `Session(get_engine())` + `session.begin()` around `service.save_fallback_reply(...)`, and logs `"agent fallback saved"` with `reason="enqueue_lost"` when it saves. Comment: this background task is an entry point, so it owns its transaction (AD-15); and the Design-decision-5 limit.
- AD-3: the guard key is an SAQ job key, covered by the SAQ-key exception (Task 5 adds it to that sentence).

- [ ] **Step 1: Fix the tests that pin old values first** `[G4]`: in `test_agent_enqueue.py`, change the `timeout == 75` assert to `22` (red until Step 4 sets the constant); add "a guard was enqueued" to `test_give_back_with_unanswered_message_enqueues`; add "no guard enqueued" to `test_send_in_handoff_enqueues_nothing` and `test_failed_send_enqueues_nothing`.
- [ ] **Step 2: Write failing tests** (say the one-line behaviour before each):
  - `test_guard_job_kwargs`: key `f"guard:{cid}:{seq}"`, `retries == 3`, `scheduled` within 1 s of `time.time() + 25`.
  - `test_send_enqueues_reply_and_guard`: the send's background task enqueues both job names (spy on `enqueue` as the existing enqueue tests do).
  - `test_guard_sends_fallback_when_job_never_ran` (the crash case): send "one", never run `answer`; `asyncio.run(worker.agent_reply_guard({}, business_id=..., conversation_id=..., seq=1))`; one `system` Message; state `"handoff"`; reason `"guard"`.
  - `test_guard_after_reply_saves_nothing`: send "one"; `chat.answer(1)`; run the guard; no `system` Message; state `"agent"`.
  - `test_give_back_replaces_the_waiting_guard` `[G3]` (real queue, no spy): send "one" (guard scheduled); take over; give back; the queue holds exactly one waiting `guard:<cid>:1`, and its `scheduled` is the give-back time + 25 (not the send time + 25).
  - `test_lost_enqueue_sends_fallback_now`: make `get_queue().enqueue` raise; send "one" through the HTTP client; the Conversation has the `system` FR-22 Message and state `"handoff"`.
  - `test_enqueue_returns_false_on_failure` for `core.jobs.enqueue`.
- [ ] **Step 3: Run** both files → the new tests FAIL.
- [ ] **Step 4: Implement** as in Interfaces, plus `AGENT_REPLY_TIMEOUT_SECONDS = 22` in `core/jobs.py` with a comment (10 s lock wait + 9 s turn + two short transactions + margin; ends before the 25 s guard).
- [ ] **Step 5: Run** both files, then the whole backend suite (`uv run pytest -q`) → PASS.
- [ ] **Step 6: Commit** `feat(agent): a guard job 25 s after each enqueue; give back replaces it; a lost enqueue falls back at once`.
- [ ] **CHECKPOINT:** stop. Ask the user one question about why a crashed worker needs the guard.

---

### Task 5: Queue wait log and docs (STANDARD)

**Files:**
- Modify: `backend/app/worker.py` (`agent_reply` logs queue wait)
- Modify: `_bmad-output/planning-artifacts/architecture/architecture-seva-desk-2026-11-01/ARCHITECTURE-SPINE.md` lines 73, 102, 103
- Modify: `_bmad-output/planning-artifacts/epics.md` (Story 6.4 criteria) `[G10]`
- Modify: `_bmad-output/implementation-artifacts/sprint-status.yaml` (`6-2-...: done`, at the very end, before the PR merges)
- Test: `backend/tests/integration/test_agent_reply.py`

**Interfaces:**
- `agent_reply` reads `job = ctx["job"]` and logs INFO `"agent job started"` with `extra={"queue_wait_ms": job.started - job.queued, "seq": seq}` (both epoch ms) before calling `reply.answer`. Only `agent_reply` logs it `[G11]`.

- [ ] **Step 1: Write the failing test** `test_worker_logs_queue_wait`: call `worker.agent_reply({"job": SimpleNamespace(queued=t_ms - 250, started=t_ms)}, ...)` with `FakeAI` (`t_ms` = now in ms, so the lock wait is not already used up); a log record `"agent job started"` has `queue_wait_ms == 250`. Update `test_worker_agent_reply_joins_the_trace` to pass the same kind of `ctx` (Task 3 already needs `ctx["job"].started`).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** the log line.
- [ ] **Step 4: Docs.**
  - Spine line 102: "One agent turn has a 9 s deadline from getting the Conversation lock (the lock wait is capped at 10 s from job start) and at most 4 tool calls."
  - Spine line 103: replace "a SAQ job timeout plus an aborted-job handler guarantee this when the worker crashes" with "while a worker is running; a SAQ job timeout plus a guard job scheduled 25 s after each enqueue guarantee this (SAQ runs no hook when a worker dies)". Add: "Deploy the worker with (or before) the API: a worker that does not know `agent_reply_guard` fails that job." `[G9]`
  - Spine line 73: add `guard:<conversation_id>:<seq>` to the SAQ-key exception.
  - `epics.md` Story 6.4: add a criterion "**Given** an agent turn **When** it calls tools **Then** it makes at most 4 tool calls (AR-12; moved from Story 6.2, which had no tools yet)."
- [ ] **Step 5: Run** the full backend suite and lint (`uv run ruff check . && uv run ruff format --check .`) → PASS.
- [ ] **Step 6: Commit** `feat(worker): log queue wait for NFR-3; spine and 6.4 notes`.

## PR notes (write these in the PR body)

- The turn clock starts at lock acquire (user decision), not at job start; AD-7 updated.
- A guard job replaces the "aborted-job handler" (SAQ runs no hook on a worker crash).
- The 4-tool-call cap moved to Story 6.4.
- Lost-enqueue limit when Valkey is fully down (Design decision 5).
- Queue wait is logged for `agent_reply` only; the guard's wait is its planned 25 s delay.
