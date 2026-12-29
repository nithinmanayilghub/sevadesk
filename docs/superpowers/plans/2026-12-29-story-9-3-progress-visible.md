# Story 9.3 — The team and the Customer see the progress — Implementation Plan

> Critiqued by an Opus subagent on 2026-12-29; its findings are in this version.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When a Technician saves a step, the Customer gets one line in the chat, and Owner and Staff see the progress on the Calendar and the Dashboard.

**Architecture:** `inbox` calls `bookings` first (lock, rules, UPDATE), then writes one system Message in the same transaction, like a Staff decision (Story 6.8). The Message is marked `is_notice`: it tells the Customer something, but it answers nothing, so an Agent reply that is owed stays owed. The Calendar rows carry `progress`; the Dashboard uses the same rows.

**Tech Stack:** FastAPI, SQLAlchemy, Alembic, Postgres; Next.js, Vitest, Playwright.

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 9.3". Issue #138. FR-34, FR-20, UX-DR6, AR-4, AR-12, AR-15, NFR-2, NFR-6, NFR-10.

## Global Constraints

- Message copy, word for word: `On the way: {Service}.`, `Started: {Service}.`, `Done: {Service}.` System Message, `lang="en"`.
- Pill copy: `On the way`, `Started`, with an icon. Only for a `confirmed` Booking. A done job shows `Completed`.
- Order in one transaction: `bookings` (Role check, capacity lock, UPDATE), then the Conversation row lock, then the Message. No commit in a service.
- `bookings` never imports `inbox`. `conversation.state` does not change. No reply job is made.
- A repeated tap writes no Message. A phone-in Booking (no Conversation) writes no Message and still works.
- URL and operation id stay: `POST /api/v1/bookings/{booking_id}/complete`, `complete_booking`.
- No id, name, or Message text in a log or trace.
- The Chat Page gets no new code (about 100 bytes left of 200 KB).
- Backend commands run in WSL, frontend commands in PowerShell in `frontend/`. The laptop is low on memory: run only the listed files; CI runs the full suites and E2E.
- Out of scope: WhatsApp or SMS for phone-in Customers, arrival times, undo, a Message for a cancel, changing how "Confirmed"/declined lines count as replies.

## The trap this story must avoid

"The Agent owes a reply" means: the newest Customer Message is newer than the newest Business-side Message (`NewestSeqs.reply`). A system Message counts as Business-side.

1. The Customer writes "Can you also check the fan?" at 10:00:00.
2. The Technician taps "On the way" at 10:00:01. A system Message lands.
3. The Agent's reply is ready at 10:00:04. `owed_chat` says "nothing owed", and the reply is dropped. The Customer waits forever.

The same rule makes the chips of the last Agent reply stale (`_tapped_chip`). So a progress line must not count as a reply. A stored flag says this. Matching on the text would break when the copy changes.

## Review Focus

1. A step lands while the Customer waits for the Agent → the reply is still saved. (Task 1)
2. A step lands after a tapped chip, before the Agent's turn → the tap still counts, and the last turn the AI reads is the Customer's. (Tasks 1, 3)
3. A step lands between the Agent's chips and the Customer's tap → the tap still counts. (Task 1)
4. The Message cannot be saved → the step is not saved. (Task 2)
5. Staff complete a job that the Technician already marked Done → 409, and no second "Done" Message. (Task 2)

## Known limits (accepted)

- The Chat Page shows chips only under the newest Message. A step hides open chips (a second booking in the same chat). The Customer can type, and the Agent offers them again. A fix needs Chat Page bytes.
- The Calendar has no poll: it shows new progress when it loads. The spec asks for 5 seconds only on the Dashboard.
- The Inbox preview shows the newest Message, so a step line can hide a waiting question there. "Confirmed" does this already.
- A "Confirmed" line still counts as a reply, as before.

## Learning tags

| File | Tag |
|---|---|
| `backend/app/modules/inbox/service.py` (step, complete, `_tell_progress`) | CORE |
| `backend/app/modules/inbox/models.py`, `repository.py` (`is_notice`, `newest_seqs`) | CORE |
| `backend/app/modules/agent/context.py` | CORE |
| `backend/app/modules/bookings/service.py`, `schemas.py`, `router.py`; `inbox/router.py`, `schemas.py` | STANDARD |
| `frontend/src/components/BookingStatus.tsx`, `CalendarView.tsx`, `BookingDetailSheet.tsx`, `Dashboard.tsx` | STANDARD |
| `frontend/e2e/journeys/uj1-book-and-confirm.e2e.ts` | STANDARD |
| migration `0019`, `openapi.json`, `schema.d.ts` | BOILERPLATE |

---

### Task 1 (CORE): A notice is not a reply

**Files:**
- Create: `backend/migrations/versions/0019_message_is_notice.py` (revision `0019`, down_revision `0018`)
- Modify: `inbox/models.py` (`Message`), `inbox/repository.py` (`newest_seqs`, `NewestSeqs` comment), `inbox/schemas.py` (`MessageOut`), `inbox/conversation.py` (`message_out`, `reply_pending` comment)
- Test: `backend/tests/integration/test_progress_messages.py` (new)

**Interfaces — Produces:**

```python
# models.py, Message
is_notice: Mapped[bool] = mapped_column(server_default=false())   # NOT NULL; old rows = False

# schemas.py, MessageOut: for the Agent's code only, never sent to a browser
is_notice: bool = Field(default=False, exclude=True)
```

`newest_seqs(...).reply` = the newest Message that is not the Customer's and not a notice.

- [ ] **Step 1: Write the failing tests.** Use the `chat` fixture style of `test_agent_reply.py`. The helper `notice(chat)` locks the Conversation and calls `conversation.append` with `Message(author_type="system", body="On the way: AC repair.", lang="en", is_notice=True)`.

```python
def test_a_notice_does_not_answer_the_customer(chat):
    ...  # Customer Message seq 1, notice seq 2
    assert newest_seqs(chat) == NewestSeqs(customer=1, reply=0)
    assert snapshot(chat).reply_pending is True

def test_a_notice_during_the_agents_turn_keeps_the_reply(chat):
    ...  # FakeAI(on_reply=lambda: notice(chat)); run answer()
    assert saved is not None and saved.author_type == "agent"

def test_a_plain_system_line_still_counts_as_a_reply(chat):
    ...  # the same line with is_notice=False
    assert snapshot(chat).reply_pending is False

def test_chips_stay_valid_after_a_notice(chat):
    ...  # Agent reply with one chip, notice, then receive_message with chip=ChipRef(seq=<agent>, index=0)
    assert saved.actions == [<that chip>]

def test_the_poll_does_not_send_is_notice(chat):
    assert "is_notice" not in poll(...)["messages"][-1]
```

- [ ] **Step 2: Run** `uv run pytest tests/integration/test_progress_messages.py -v`. Expected: FAIL, `Message` has no `is_notice`.
- [ ] **Step 3: Implement.** Migration: add the column with `server_default=sa.false()`; the downgrade drops it.
- [ ] **Step 4: Run** the file and `test_agent_reply.py test_chip_tap.py test_chat_poll.py test_migrations.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(inbox): a notice Message does not count as a reply`. **Checkpoint with the user.**

### Task 2 (CORE): Each step tells the Customer once

**Files:**
- Modify: `bookings/schemas.py`, `bookings/service.py` (`save_own_step`), `bookings/router.py` (remove the complete route, fix the header comment), `inbox/service.py`, `inbox/router.py`, `inbox/schemas.py`
- Test: `test_progress_messages.py`, `test_job_steps.py` (`_tap` returns `.answer`), `test_jobs_api.py`

**Interfaces — Produces:**

```python
# bookings/schemas.py
@dataclass(frozen=True)
class SavedStep:
    """One tap's result. inbox needs more than the page: did it write, and whom to tell."""
    answer: JobStepOut
    written: bool                     # False for a repeated tap: tell nobody
    service_id: uuid.UUID
    conversation_id: uuid.UUID | None # None = phone-in

# bookings/service.py
def save_own_step(session, actor, booking_id, step) -> SavedStep: ...

# inbox/schemas.py, beside CONFIRMED_PREFIX
PROGRESS_PREFIXES: dict[JobStep, str] = {"on_the_way": "On the way: ", "started": "Started: ", "done": "Done: "}

# inbox/service.py
def save_job_step(session, actor, booking_id, step) -> JobStepOut: ...
def complete_booking(session, actor, booking_id) -> BookingOut: ...
def _tell_progress(session, conversation_id: uuid.UUID | None, service_id: uuid.UUID, step: JobStep) -> None: ...
```

`_tell_progress` returns at once for `conversation_id is None`. Else it locks the Conversation and appends the notice. `_tell_customer` and `_tell_progress` share one private function, so "lock, 404 if the chat is gone, append" is written once. `append` raises the chat version, so the poll shows the line; remove the "No version bump" comment in `save_own_step`.

The complete route moves to `inbox/router.py` with the full path `/bookings/{booking_id}/complete`, the same `operation_id`, and the same `responses`.

- [ ] **Step 1: Write the failing tests.** A `chat_job` fixture: the shop of `booking_helpers`, a Customer chat, and a Booking confirmed for MON_10 from that chat (`POST /inbox/conversations/{id}/bookings`), assigned to the Owner.

```python
def test_each_step_tells_the_customer(chat_job):
    ...  # on_the_way, started, done over HTTP; then the Customer polls
    assert system_bodies(chat) == ["On the way: Fan repair.", "Started: Fan repair.", "Done: Fan repair."]
    assert after["snapshot"]["conversation_state"] == "agent"

@pytest.mark.parametrize("step", ["on_the_way", "started", "done"])
def test_a_repeated_tap_tells_once(chat_job, step):
    assert len(system_bodies(chat)) == 1

def test_complete_from_the_calendar_tells_done(chat_job):
    ...  # POST /bookings/{id}/complete
    assert system_bodies(chat) == ["Done: Fan repair."]

def test_complete_after_done_is_409_and_tells_once(chat_job):
    assert response.status_code == 409
    assert system_bodies(chat) == ["Done: Fan repair."]

def test_a_refused_step_tells_nothing(chat_job):
    ...  # cancelled first, then "started" -> 409
    assert system_bodies(chat) == []

def test_a_phone_in_job_writes_no_message(ravis_job):
    ...  # all three steps give 200, and complete on a second phone-in gives 200
    assert count_messages(business_id) == 0

def test_no_message_no_step(chat_job, monkeypatch):
    ...  # patch inbox.service.append after the fixture; pytest.raises(RuntimeError)
    assert row.on_the_way_at is None

def test_a_step_in_a_handoff_keeps_the_handoff(chat_job):
    assert conversation.state == "handoff"

def test_a_step_makes_no_reply_job(chat_job, job_queue):
    ...  # the Customer waits for a reply; job_queue.calls.clear(); then the step
    assert job_queue.calls == []
```

- [ ] **Step 2: Run** the file. Expected: FAIL (no system Messages).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the file and `test_job_steps.py test_own_jobs.py test_jobs_api.py test_booking_state.py test_booking_versions.py test_request_decisions_api.py test_role_access.py test_tenant_isolation.py`, `tests/unit`, `uv run lint-imports`, `uv run ruff check .`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(inbox): tell the Customer each job step`. **Checkpoint with the user.**

### Task 3 (CORE): What the Agent reads and says

**Files:**
- Modify: `backend/app/modules/agent/context.py` (`_turn_text`, `read_facts`), `flow.py` (`_SENT_STATES`), `guardrails.py`
- Test: `test_agent_context.py`, `test_agent_flow.py`, `test_agent_guardrails.py` (unit), `test_progress_messages.py`

**Interfaces — Produces:**

```python
PROGRESS_TEXTS: dict[JobStep, str] = {
    "on_the_way": "(The technician is on the way. The arrival time is not known.)",
    "started": "(The technician started the job.)",
    "done": "(The technician finished the job.)",
}
def notices_first(history: list[MessageOut]) -> list[MessageOut]: ...
```

`notices_first` looks at the Messages after the newest Business-side Message that is not a notice. It puts the notices first, then the Customer Messages, each in seq order. Nothing is dropped, the last turn is the Customer's, and the open Customer Messages stay together. `read_facts` calls it once, first. `tapped_chip` and `only_tapped` then need no change. `_turn_text` uses a progress text only when `message.is_notice`.

`_SENT_STATES` also gets `"completed"`. Today a "Thanks!" after a done job falls to step `price`, and the reply shows a new "Accept ₹499" chip. `start_new_booking` stays allowed.

`guardrails.py`: a promise of a duration fails the check (FR-20). A preposition or postposition is needed, so "an hour ago" passes. English: `in|within|after` + (`about`) + number word, `a`, `an`, `half an`, `few`, `a few` + `minute(s)|hour(s)`. Hinglish and Hindi: number word + `minute|ghante|मिनट|घंटे` + `mein|me|में`.

- [ ] **Step 1: Write the failing tests**
  - Each progress notice → `Turn("business", PROGRESS_TEXTS[step])`, with no digit. The same words without the flag, or from a Customer, stay as typed.
  - `notices_first`: `[c1, notice, c2]` → `[notice, c1, c2]`; `[c, notice]` → `[notice, c]`; `[agent, notice]` is unchanged.
  - `[agent chips, typed question, notice, tap]` → the tap is found, and `only_tapped` is False.
  - Flow: `completed` is at step `sent`, with no chips, and `start_new_booking` is allowed.
  - Guardrail refuses: "He will reach you in ten minutes.", "He will come within an hour.", "He will be there in half an hour.", "Technician ek ghante mein pahunch jayega." It allows: "The technician is on the way.", "You wrote to us an hour ago."
  - Integration: a done job, then "Thanks!" → the Agent's reply has no chips.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tests/unit`, `test_progress_messages.py`, `test_agent_facts.py`, `test_agent_reply.py`, `test_agent_guardrail_flow.py`, `test_new_booking_round.py`. Expected: PASS. The smoke Evals run in CI and must pass.
- [ ] **Step 5: Commit** `feat(agent): read job progress as neutral lines`. **Checkpoint with the user.**

### Task 4 (STANDARD): The team sees the progress

**Files:**
- Modify: `bookings/schemas.py` (`CalendarBooking.progress: JobProgress`), `bookings/service.py` (`list_calendar`), `frontend/openapi.json`, `frontend/src/api/schema.d.ts`, `BookingStatus.tsx`, `CalendarView.tsx`, `BookingDetailSheet.tsx`, `Dashboard.tsx`
- Test: `test_calendar.py`, `test_dashboard_api.py`, `test_dashboard_bookings.py` (builds `CalendarBooking` by hand: add `progress`), `BookingStatus.test.tsx`, `CalendarView.test.tsx`, `BookingDetailSheet.test.tsx`, `Dashboard.test.tsx`

**Interfaces — Produces:**

```tsx
export type JobProgress = components["schemas"]["CalendarBooking"]["progress"];
export function BookingStatusLabel(props: { state: BookingState; progress?: JobProgress })
export function BookingStatus(props: { state: BookingState; progress?: JobProgress })
```

Icons: `Truck` for `On the way`, `Wrench` for `Started`. Both keep the emerald color of confirmed. The rule "progress counts only while confirmed" is in one function in `BookingStatus.tsx`. A Dashboard row shows the pill only when the job is on the way or started.

- [ ] **Step 1: Write the failing tests**
  - Backend: a Booking with `on_the_way_at` gives `progress == "on_the_way"` in the Calendar and in the Dashboard's `jobs_today`; a completed one is not in `jobs_today`.
  - `BookingStatus`: confirmed + `on_the_way` → `On the way`; confirmed + `started` → `Started`; both with a hidden icon; confirmed + `not_started` → `Confirmed`; completed + `started` → `Completed`.
  - `CalendarView` block and `BookingDetailSheet` show `On the way`. After "Mark completed" the block shows `Completed`.
  - `Dashboard`: a poll whose answer changes `not_started` → `on_the_way` shows the pill; a `not_started` job shows none.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** Then `uv run python -m app.export_openapi ../frontend/openapi.json` and `npm run gen:api`.
- [ ] **Step 4: Run** the four frontend files, `npx tsc --noEmit`, `npm run lint`, and the three backend files. Expected: PASS.
- [ ] **Step 5: Commit** `feat(frontend): show job progress on the Calendar and the Dashboard`.

### Task 5 (STANDARD): The browser journey and the docs

**Files:**
- Modify: `frontend/e2e/journeys/uj1-book-and-confirm.e2e.ts`, `frontend/e2e/support/api.ts` (`openEveryDay`: `00:00`–`23:59`), `_bmad-output/implementation-artifacts/sprint-status.yaml`

- [ ] **Step 1: Extend UJ-1.** The Owner is the one Technician and is on `/app/jobs` already. For each of On the way, Started, Done (then "Yes" in the dialog): tap, wait for the `/steps` answer, then expect `/^On the way: AC service\.$/` (and so on) in the Customer's chat log with `timeout: 6_000`. The buttons are named `On the way for Asha`, and so on. Start `waitForResponse` in a `Promise.all` with the tap; for Done, with the "Yes" tap. It runs in all six projects, so also at 360px.
- [ ] **Step 2: The late evening.** A 60-minute job cannot start today after about 22:30 IST, and a step works only on the job's day. Read the picked chip's label. If it does not start with `Today`, add a test annotation that says why, and stop before the steps.
- [ ] **Step 3: Check** `npx tsc --noEmit`, `npm run lint`, `npm run build`, `npm run check:chat-size`. Expected: PASS, Chat Page at most 200 KB. CI runs the journey.
- [ ] **Step 4: Commit** `test(e2e): the Customer sees each job step`.

After Task 5: whole-branch Opus review, mattpocock review, then `docs/agents/after-story.md` (9.3 is the last story of the epic: also `architecture-map.md` and the 5-sentence explanation).
