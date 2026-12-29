# Story 9.2 — A Technician updates Job Progress — Implementation Plan

> Checked against the merged 9.1 code (`1711895`) on 2026-12-29.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On the Jobs page, a User marks their own job On the way, Started, and Done. The system saves the time of each step.

**Architecture:** A Booking gets three nullable times: `on_the_way_at`, `started_at`, `completed_at`. `bookings/status.py` works out the Job Progress and the steps still possible from them; nothing stores the progress itself. One route in `inbox` calls `bookings.save_own_step`, which takes the capacity lock like every other Booking write and then runs one guarded `UPDATE … WHERE state = 'confirmed'`.

**Tech Stack:** FastAPI, SQLAlchemy, Alembic, Postgres; Next.js, openapi-fetch, shadcn AlertDialog, Vitest.

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 9.2". Issue #137. FR-33, FR-10, FR-11, FR-27, FR-35 (only the completed time), AR-2, AR-5, AR-14, AR-15, NFR-1, NFR-8, UX-DR31.

## Global Constraints

- Job Progress is `not_started`, `on_the_way`, or `started`. It is not a Booking state. The Booking stays `confirmed`, and holds its Slot, until it is `completed`.
- Steps are `on_the_way`, `started`, `done`, in this order. A step can be skipped. No step can be undone. A skipped step has no saved time.
- Steps work only when `starts_at` < 00:00 Business time of tomorrow. "Tomorrow" comes from `business_service.business_clock(session)`, never the server or browser date.
- Only the assigned User: `technician_membership_id == actor.membership_id` for EVERY Role. Anything else is a 404, before any 409. Do not use `assigned_bookings_filter` (it returns None for Owner and Staff).
- Lock order: Role check → capacity lock → read the clock and the row → guarded UPDATE. No commit in the service.
- `cancel` and `complete` in `status.MOVES` keep `USE_INBOX_AND_BOOKINGS`. A step is not a `BookingAction`, so the Calendar sheet stays read-only for a Technician-only User.
- `state` is written only by `BookingRepository.move_state` (guard: `test_conversation_state_owner.py`). The capacity lock is reached only through `_capacity_writer` (guard: `test_capacity_writer_guard.py`). Neither allow-list changes.
- `bookings` never imports `inbox`.
- No id, name, phone, address, or problem in a log or trace event.
- Copy from the spec, word for word: `On the way`, `Started`, `Done`, `Mark this job as done?`, `This cannot be undone.`, `Yes`, `This booking was cancelled.`
- Copy we chose (Decision 2): `Not started`, `No`, `This job is already started.`, `This job is already done.`, `You can update this job on its day.`, `Could not update the job. Try again.` A 404 shows the server's own text, `We could not find that.`
- Buttons are at least 44px high (`min-h-11`).
- Out of scope (Story 9.3): Messages to the Customer, progress on the Calendar or Dashboard, moving the `complete` route into `inbox`, `agent/context.py`, the Playwright progress journey. Also out: undo, notes, photos, a backfill of old times.
- Backend commands run in WSL: `wsl --cd "C:\Books\DataSense Community\Seva Desk\backend" -- bash -lc "uv run …"`. Frontend commands run in PowerShell in `frontend/`.

## The rules for one tap

`save_own_step` checks these in order. The first match wins.

| # | The job, read under the lock | Answer |
|---|---|---|
| 1 | Missing, another Business's, or not assigned to this User | 404 |
| 2 | Cancelled | 409 `This booking was cancelled.` |
| 3 | This step is saved already (`done` = the Booking is `completed`) | 200, nothing written |
| 4 | Completed | 409 `This job is already done.` |
| 5 | Starts tomorrow or later | 409 `You can update this job on its day.` |
| 6 | `on_the_way`, but the job is started | 409 `This job is already started.` |
| 7 | Else | save the step, 200 |

## Review Focus

1. Two devices tap "Started" at the same moment → both get a success, and one time is saved: the first. (Task 3)
2. A cancel and a "Done" at the same moment, in both orders → exactly one wins, and the loser gets a 409. (Task 3)
3. An Owner sends a step for a Technician's job → 404 and no change, although the Owner may complete it on the Calendar. (Tasks 3, 4)
4. Just after midnight in India it is still yesterday in UTC → a job of today can be updated, and a job at 00:00 tomorrow cannot. (Tasks 2, 3)
5. The job was cancelled, so the reload removes its card → the message "This booking was cancelled." stays on the page. If the reload fails, the other jobs stay too. (Task 5)

## Known limits (accepted)

- A Booking completed before this story has no `completed_at`. The Owner Assistant (FR-35) must expect NULL.
- A step waits for the Business's capacity lock, although "On the way" and "Started" free nothing. The wait is short, and one lock order for all writes is simpler and safer.
- No code moves a confirmed Booking to another Technician today (`change` works only on a request). The guarded UPDATE for a step checks the Technician anyway.
- A page left open past midnight shows yesterday's buttons until it loads again. The server still decides.

## Decisions (the Opus critique agreed with both, 2026-12-29)

1. **A late retry.** "On the way" was saved, then "Started" was saved, then the slow first tap arrives again. The spec says "already started → 409", and also "already saved → success". **Decided: success, nothing written** (rule 3 before rule 6). The 409 is for a job where "On the way" was skipped. The same rule makes "Done" a success when Staff completed the job first: the job is done, and it leaves the list.
2. **Copy the spec does not give.** **Decided:** the "Copy we chose" line above.

## Learning tags

| File | Tag |
|---|---|
| `backend/app/modules/bookings/status.py` (progress and step rules) | CORE |
| `backend/app/modules/bookings/service.py`, `repository.py` (guarded step, one completed time) | CORE |
| `backend/app/modules/bookings/models.py` (three times) | CORE |
| `backend/app/modules/accounts/permissions.py`, `schemas.py` (new FR-10 row) | CORE |
| `backend/app/modules/bookings/schemas.py`, `backend/app/modules/inbox/service.py`, `router.py`, `schemas.py` | STANDARD |
| `frontend/src/components/JobSteps.tsx`, `JobsView.tsx` | STANDARD |
| migration `0018`, `openapi.json`, `schema.d.ts` | BOILERPLATE |

---

### Task 1 (CORE): Save the time when a Booking is completed

**Files:**
- Create: `backend/migrations/versions/0018_job_progress.py` (revision `0018`, down_revision `0017`)
- Modify: `backend/app/modules/bookings/models.py` (`Booking`), `repository.py` (`move_state`), `service.py` (`_move_state`)
- Test: `backend/tests/integration/test_booking_state.py`

**Interfaces — Produces:**

```python
# models.py, Booking: all DateTime(timezone=True), nullable
on_the_way_at: Mapped[datetime | None]
started_at: Mapped[datetime | None]
completed_at: Mapped[datetime | None]

# repository.py, BookingRepository: `values` are written in the same UPDATE as the state
def move_state(
    self, booking_id: uuid.UUID, from_state: str, to_state: str, values: dict[str, object] | None = None
) -> bool: ...

# service.py: the part of _move_state after the lock. Task 3 uses it for "done".
def _move(
    session: Session, bookings: BookingRepository, booking_id: uuid.UUID, action: BookingAction, now: datetime
) -> Booking: ...
```

`_move` holds the guarded UPDATE, the 404 or `BookingStateChanged`, and `_record_write`. For a move to `completed` it also writes `completed_at = now`, so this time is written in one place. `_move_state` becomes: `_capacity_writer`, the clock (after the lock), `_move`, `_to_out`.

When the UPDATE changes 0 rows, `_move` calls `get()` (None = 404), then `session.refresh(row)`, then raises `BookingStateChanged(row.state)`. Without the refresh, a row that the session already holds shows the wrong state.

In `move_state`, keep the dict literal inside the call: `update_where({**(values or {}), "state": to_state}, …)`. The guard `test_conversation_state_owner.py` sees only a literal, and `state` last means `values` cannot replace it.

- [ ] **Step 1: Write the failing tests** (add a small `_row(business_id, booking_id) -> Booking` helper)

```python
def test_complete_saves_the_time(sign_up_owner):
    ...  # book(MON_10, "confirmed"), _run(COMPLETE)
    assert _row(business_id, booking_id).completed_at == NOW

def test_cancel_saves_no_completed_time(sign_up_owner):
    ...  # _run(CANCEL)
    assert _row(business_id, booking_id).completed_at is None

def test_second_complete_keeps_the_first_time(sign_up_owner, monkeypatch):
    ...  # _run(COMPLETE); business_service._now -> NOW + HOUR; second COMPLETE raises BookingStateChanged
    assert _row(business_id, booking_id).completed_at == NOW

def test_a_refused_move_names_the_real_state(sign_up_owner):
    ...  # one session: load the row, raw SQL sets state = 'cancelled', then _move(…, "complete", NOW)
    assert "cancelled" in refused.value.message
```

- [ ] **Step 2: Run** `uv run pytest tests/integration/test_booking_state.py -v`. Expected: FAIL, `Booking` has no attribute `completed_at`.
- [ ] **Step 3: Implement** the migration (add three nullable columns; downgrade drops them), the model columns with a short comment ("NULL = skipped, not done yet, or before Story 9.2"), `move_state`, and `_move`.
- [ ] **Step 4: Run** the file, then `test_booking_requests.py test_booking_versions.py test_migrations.py` and `tests/unit/test_conversation_state_owner.py tests/unit/test_capacity_writer_guard.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(bookings): save when a Booking is completed`. **Checkpoint with the user.**

### Task 2 (CORE): The Job Progress rules

**Files:**
- Modify: `backend/app/modules/bookings/status.py` (also its header comment)
- Test: `backend/tests/unit/test_job_progress.py` (new; `Booking(...)` objects in memory, no database)

**Interfaces — Produces:**

```python
JobProgress = Literal["not_started", "on_the_way", "started"]
JobStep = Literal["on_the_way", "started", "done"]

def job_progress(row: Booking) -> JobProgress: ...
    # started_at wins, then on_the_way_at, else not_started

def step_saved(row: Booking, step: JobStep) -> bool: ...
    # "done" = the state is completed (an old completed row has no completed_at)

def possible_steps(row: Booking, end_of_today: datetime) -> tuple[JobStep, ...]: ...
    # () unless confirmed AND starts_at < end_of_today; else the steps after the current progress
```

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize(("on_the_way_at", "started_at", "expected"), [
    (None, None, "not_started"), (T1, None, "on_the_way"), (T1, T2, "started"),
    (None, T2, "started"),  # "On the way" was skipped
])
def test_progress_comes_from_the_step_times(...): ...

@pytest.mark.parametrize(("on_the_way_at", "started_at", "expected"), [
    (None, None, ("on_the_way", "started", "done")), (T1, None, ("started", "done")),
    (T1, T2, ("done",)), (None, T2, ("done",)),
])
def test_only_later_steps_are_possible(...): ...

@pytest.mark.parametrize("state", ["requested", "declined", "expired", "completed", "cancelled"])
def test_no_steps_unless_confirmed(state): ...            # == ()

def test_steps_stop_at_the_end_of_today():
    # starts one minute before end_of_today: 3 steps. Starts exactly at end_of_today: ().
    # Starts 9 days ago: 3 steps.

def test_old_completed_booking_counts_as_done():
    # state "completed", completed_at None
    assert step_saved(row, "done") is True
```

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_job_progress.py -v`. Expected: FAIL, cannot import `job_progress`.
- [ ] **Step 3: Implement** the three functions. No SQL and no clock in them.
- [ ] **Step 4: Run** the file and `tests/unit/test_booking_status_rules.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(bookings): work out Job Progress from the step times`. **Checkpoint with the user.**

### Task 3 (CORE): `save_own_step`

**Files:**
- Modify: `backend/app/modules/accounts/schemas.py` (`Permission`), `permissions.py` (`ALLOWED_ROLES`)
- Modify: `backend/app/modules/bookings/repository.py`, `schemas.py`, `service.py` (also the file header list)
- Test: `backend/tests/integration/test_job_steps.py` (new)
- Test: `backend/tests/unit/test_permissions.py`, `backend/tests/integration/test_login.py`, `test_role_access.py` (the permission lists)

**Interfaces — Consumes:** `_capacity_writer`, `_move` (Task 1), `possible_steps`, `step_saved`, `job_progress` (Task 2). **Produces:**

```python
# accounts: a new row of the FR-10 table, after SEE_OWN_BOOKINGS; Owner, Staff, Technician
Permission.UPDATE_OWN_JOBS = "update_own_jobs"

# repository.py, BookingRepository: one guarded UPDATE, only for the two steps that keep the state.
# WHERE id, technician, state = 'confirmed', started_at IS NULL, and the step's own column IS NULL.
def save_step(
    self, booking_id: uuid.UUID, technician_id: uuid.UUID, step: Literal["on_the_way", "started"], now: datetime
) -> bool: ...

# schemas.py
class JobStepOut(BaseModel):
    booking_id: uuid.UUID
    state: BookingState      # "confirmed", or "completed" after Done
    progress: JobProgress    # has a meaning only while the state is confirmed
    steps: list[JobStep]     # the steps still possible

# service.py
class JobStepRefused(AppError):  # 409, code "job_step_refused"; the message says why
    def __init__(self, message: str): ...

def save_own_step(session: Session, actor: Actor, booking_id: uuid.UUID, step: JobStep) -> JobStepOut: ...
```

Order inside `save_own_step`: `_capacity_writer(session, actor, Permission.UPDATE_OWN_JOBS)`, then the clock, then the row, then the table "The rules for one tap". "Done" uses `_move(…, "complete", …)`. The other steps use `save_step`, then ALWAYS `session.refresh(row)`, then check the result (like `_settle`). If `save_step` changed 0 rows, raise `BookingStateChanged` (the last net, like `_settle`).

After `save_step`, add only the trace event `booking.step_saved` with `{"step": step}`. Do not call `_record_write`: the Chat Page shows nothing new in this story, so there is no version to bump. "Done" keeps the bump it has through `_move`.

- [ ] **Step 1: Write the failing tests** (service level, one transaction per tap; `_tap(business_id, actor, booking_id, step)`, `_row(…)`, and `_at(monkeypatch, moment)` that replaces `business_service._now`)

```python
def test_each_step_saves_its_time(...):              # taps at NOW, +1h, +2h
    assert (row.on_the_way_at, row.started_at, row.completed_at) == (NOW, NOW + HOUR, NOW + 2 * HOUR)
    # the answers: ("confirmed", "on_the_way", ["started", "done"]), ("confirmed", "started", ["done"]),
    # then state "completed", steps []

@pytest.mark.parametrize("step", ["on_the_way", "started"])
def test_slot_stays_held(step, ...):                 # one Technician
    assert row.state == "confirmed"
    assert MON_10 not in free_starts

@pytest.mark.parametrize("step", ["started", "done"])
def test_a_skipped_step_has_no_time(step, ...):
    # started: on_the_way_at is None. done: on_the_way_at and started_at are None.

def test_on_the_way_after_a_direct_start_is_refused(...):
    assert (refused.status_code, refused.message) == (409, "This job is already started.")
    assert row.on_the_way_at is None

@pytest.mark.parametrize("step", ["on_the_way", "started", "done"])
def test_a_repeated_tap_keeps_the_first_time(step, ...):   # the second tap one hour later: no error
    assert saved_time == NOW

def test_a_late_on_the_way_retry_changes_nothing(...):     # on_the_way, started, on_the_way again
    assert out.progress == "started"
    assert (row.on_the_way_at, row.started_at) == (NOW, NOW + HOUR)

def test_done_after_staff_completed_is_a_success(...):     # the Owner's complete, then the Technician's done
    assert out.state == "completed"
    assert row.completed_at == NOW

def test_started_after_staff_completed_is_refused(...):
    assert refused.message == "This job is already done."

def test_a_step_on_a_cancelled_job_is_refused(...):        # also for a step saved before the cancel
    assert (refused.status_code, refused.message) == (409, "This booking was cancelled.")
    assert row.completed_at is None

def test_the_day_follows_the_business_clock(...):
    # NOW is Mon 00:00 IST, still Sunday in UTC. Mon 23:30 IST works.
    # Tue 00:00 IST: 409 "You can update this job on its day.", and no time is saved.

def test_an_older_job_can_be_updated(...):                 # starts 9 days ago

@pytest.mark.parametrize("asker", ["owner", "staff", "second_technician"])
def test_a_job_of_someone_else_is_404(asker, ...):         # all 3 steps; the job is the first Technician's
    # NotFound; the row does not change. The same for a job of tomorrow, a cancelled job, and a
    # completed job: 404, not 409 (a 409 would tell them that the job exists).

def test_two_devices_start_at_once_one_time_is_saved(...):
    # Like test_booking_state.py: session 1 taps "started" at NOW, not committed. The clock moves
    # one hour. A thread taps "started" and must wait. Session 1 commits.
    assert waited and "error" not in result
    assert row.started_at == NOW

@pytest.mark.parametrize("first", ["cancel", "done"])
def test_cancel_and_done_at_once_one_wins(first, ...):
    # cancel first: the thread's done raises JobStepRefused; the state is cancelled, no completed_at.
    # done first: the thread's cancel raises BookingStateChanged; the state is completed, with its time.

def test_the_guarded_update_alone_lets_one_win(...):
    # Repository level, WITHOUT the capacity lock: move_state(… "cancelled") is not committed; a
    # thread runs move_state(… "completed", {"completed_at": NOW}), waits, and gets False.

def test_save_step_never_writes_twice_or_on_a_cancelled_job(...):
    # Repository level: save_step returns False for a saved step, for on_the_way on a started job,
    # for a cancelled job, and for another Technician's id.
```

In `test_permissions.py`, add the row for all three Roles and update the two lists. Update the lists in `test_login.py` and `test_role_access.py`.

- [ ] **Step 2: Run** `uv run pytest tests/integration/test_job_steps.py tests/unit/test_permissions.py -v`. Expected: FAIL, no attribute `save_own_step` and `UPDATE_OWN_JOBS`.
- [ ] **Step 3: Implement.** `end_of_today = clock.midnight(clock.today + timedelta(days=1))`.
- [ ] **Step 4: Run** both files, `test_booking_state.py test_calendar.py test_login.py test_role_access.py`, the two guard tests, and `uv run lint-imports`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(bookings): save a step of your own job`. **Checkpoint with the user.**

### Task 4 (STANDARD): The route, and progress in the list

**Files:**
- Modify: `backend/app/modules/bookings/schemas.py` (`JobOut`), `service.py` (`list_own_jobs`)
- Modify: `backend/app/modules/inbox/schemas.py`, `service.py`, `router.py` (also both header comments)
- Modify: `backend/tests/integration/test_tenant_isolation.py` (`ISOLATION_CHECKS`)
- Regenerate: `frontend/openapi.json`, `frontend/src/api/schema.d.ts`
- Modify: the `JobOut` test data in `frontend/src/components/JobsView.test.tsx`, so the typecheck passes
- Test: `backend/tests/integration/test_own_jobs.py`, `test_jobs_api.py` (both from 9.1)

**Interfaces — Produces:**
- `JobOut.progress: JobProgress` and `JobOut.steps: list[JobStep]` (last two fields)
- `JobStepIn(BaseModel)` with `step: JobStep`, in `inbox/schemas.py`. `JobStep` comes from `bookings.schemas`.
- `service.save_job_step(session: Session, actor: Actor, booking_id: uuid.UUID, step: JobStep) -> JobStepOut` in `inbox`: one call to `bookings_service.save_own_step`. The route is in `inbox` because of the Epic 9 notes.
- `POST /api/v1/jobs/{booking_id}/steps`, `operation_id="save_job_step"`, body `JobStepIn`, status 200, responses 401, 403, 404, 409, 422

- [ ] **Step 1: Write the failing tests**

```python
# test_own_jobs.py
def test_jobs_carry_progress_and_possible_steps(...):
    # today, "on_the_way" saved: ("on_the_way", ["started", "done"]); today, untouched: all 3 steps
    # tomorrow: ("not_started", [])

# test_jobs_api.py
def test_technician_moves_own_job_to_done(...):      # 3 POSTs give 200; then GET /api/v1/jobs has no jobs
def test_owner_cannot_step_a_technicians_job(...):   # @pytest.mark.isolation
    assert_not_found(response)                       # then the Technician's GET still says "not_started"
def test_step_on_a_cancelled_job_gives_409(...):     # the Owner cancels through the API
    assert response.json()["error"] == {"code": "job_step_refused", "message": "This booking was cancelled."}
def test_unknown_step_is_422(...):                   # {"step": "undo"}
def test_a_step_needs_a_log_in(...):                 # 401
def test_technician_still_cannot_cancel_or_complete(...):
    # their own job: both /api/v1/bookings/{id}/… routes give 403, and GET /api/v1/calendar gives actions == []
def test_steps_put_no_personal_data_in_logs_or_traces(caplog, spans, ...):
    # the same 4 values as the 9.1 test. The event booking.step_saved has only {"step": "on_the_way"}.
```

In `test_tenant_isolation.py`, `check_save_job_step(owners)`: B phones in a job; A posts each of the 3 steps on B's Booking id and gets `assert_not_found`; B's row is still `confirmed` with no step times.

- [ ] **Step 2: Run** `uv run pytest tests/integration/test_own_jobs.py tests/integration/test_jobs_api.py tests/integration/test_tenant_isolation.py -v`. Expected: FAIL (no field `progress`, 404 for the new route, "listed endpoint no longer exists").
- [ ] **Step 3: Implement** the two fields, the service function, and the route.
- [ ] **Step 4: Regenerate** the API files: `uv run python -m app.export_openapi ../frontend/openapi.json` (WSL), then `npm run gen:api` (PowerShell). Add `progress` and `steps` to the frontend test data.
- [ ] **Step 5: Run** the three files, `uv run pytest -m isolation`, `uv run lint-imports`, `npm run typecheck`. Expected: PASS.
- [ ] **Step 6: Commit** `feat(inbox): add POST /api/v1/jobs/{booking_id}/steps`.

### Task 5 (STANDARD): Step buttons on the Jobs page

**Files:**
- Create: `frontend/src/components/JobSteps.tsx`, `frontend/src/components/JobSteps.test.tsx`
- Modify: `frontend/src/components/JobsView.tsx`, `JobsView.test.tsx`

**Interfaces — Produces:**

```tsx
type Job = components["schemas"]["JobOut"];
type JobStepOut = components["schemas"]["JobStepOut"];

// The buttons of one job, and the Done dialog. It holds no rules: it draws job.steps.
export function JobSteps(props: {
  job: Job;
  onStart: () => void;                                   // a request starts: the page clears its old message
  onSaved: (saved: JobStepOut) => void;
  onProblem: (message: string, reload: boolean) => void; // the page shows it, and may load again
}): React.ReactNode;
```

**Where the message lives:** in `JobsView`, not in the card. After a cancel, the reload removes the card, and a message inside it would go too. Draw it as `role="alert"`, sticky at the top of the list, so a tap on the last job still shows it.

**Which reload:** `refresh()`, which `JobsView` already has from 9.1 (it keeps the list when it fails, and shows the "may be old" line). Do not use `jobs.reload()` after a 409: when it fails, it replaces the whole list with `LoadFailed`, and the Technician loses the addresses.

**A step saved while `refresh()` runs:** `replace` drops the older list, so a cancelled job could stay on the page. `JobsView` remembers that a refresh is running (a ref). If one is running when a step is saved, call `refresh()` again after `replace`.

**No tap on the wrong button:** the buttons sit in a grid with 3 fixed columns, one per step. When "On the way" goes away, its place stays empty. In a normal row "Started" would move under the finger, and a double tap would save it.

**Focus:** the tapped button goes away, so put the focus on a stable place (like `ClosedDaysSettings.tsx`). After a saved step: the heading of that card (`tabIndex={-1}`). When the card goes away: the page's `h1`. A `role="status"` line (sr-only) reads the new progress, or "Done", to a screen reader.

- [ ] **Step 1: Write the failing tests**

`JobSteps.test.tsx` (mock `api.POST` as in `BookingDetailSheet.test.tsx`):
- `draws only the steps the server allows`: `steps: ["started", "done"]` → `Started` and `Done`, no `On the way`; each has class `min-h-11`. `steps: []` → no buttons.
- `each button names its Customer` for screen readers: `Started for Asha`; with no name, `Started for customer`. The visible text stays `Started`.
- `On the way sends one request at once`: body `{ step: "on_the_way" }`, no dialog, then `onSaved` with the answer.
- `each step keeps its own column`: `Started` has the same column class with 3 steps and with 2.
- `a double tap sends one request`: two clicks before the answer → `POST` called once.
- `Done asks first`: the dialog shows `Mark this job as done?` and `This cannot be undone.`; no request yet. `No` closes it with no request. `Yes` sends `{ step: "done" }`.
- `a 409 or a 404 gives the server's message and asks for a reload`: `onProblem("This booking was cancelled.", true)`.
- `a network failure or a 500 can be tried again`: `onProblem("Could not update the job. Try again.", false)`; a second tap sends a new request.
- `a request with no answer stops after 10 seconds`: fake timers, a `POST` that ends only when its `signal` aborts → `onProblem("Could not update the job. Try again.", false)`, and the buttons work again. A retry is safe: a saved step stays as it is.
- `a 401 shows no message`: the API client already goes to `/login`.

`JobsView.test.tsx` (its `api` mock has only `GET`: add `POST: vi.fn()` and reset it):
- `shows the progress as text`: a `Progress` row with `Not started`, `On the way`, or `Started`.
- `a saved step changes only its own job`: with two jobs, the first shows `On the way` and loses that button; the second does not change; no new GET.
- `Done removes the job`; when it was the last one, `No jobs in the next 7 days.` shows.
- `a cancelled job: the message stays after the reload removes the card`.
- `a failed reload after a 409 keeps the other jobs`: the message and `Could not update. This list may be old.` both show.
- `the next tap clears the old message`.
- `an older list cannot undo a saved step`: the return reload starts, the step is saved, then the old list arrives → the job still shows `On the way`, and a second GET was sent.
- `a saved step does not lose the reload after a 409`: job A gets a 409 and its GET waits; job B is saved → a second GET, and its answer removes A.
- `focus goes to the card heading after a step, and to the page heading when the card goes away`: `toHaveFocus()` for a step, for Done, and for a cancelled job.

- [ ] **Step 2: Run** `npm test -- JobSteps JobsView`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement.** Stop the request after 10 s with an `AbortController`, like `refresh()`. Use a `useRef` flag against double taps, and `aria-disabled` while busy, like `BookingDetailSheet`. `JobsView` uses `jobs.replace((current) => …)`: a `completed` answer removes the job; any other answer copies `progress` and `steps`.
- [ ] **Step 4: Run** `npm test`, `npm run lint`, `npm run typecheck`, `npm run build`, `npm run check:chat-size`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(frontend): mark a job On the way, Started, and Done`.

### Task 6 (STANDARD): Full checks and docs

**Files:**
- Modify: `_bmad-output/implementation-artifacts/sprint-status.yaml`; `README.md` only if it lists the routes or what the Jobs page does

- [ ] **Step 1: Run the full checks:** `uv run pytest --cov`, `ruff check .`, `ruff format --check .`, `lint-imports`, `npm test`.
- [ ] **Step 2: Run the existing E2E suite** with the stack from the 9.1 plan: `npx playwright test uj1`. Expected: PASS. No new journey here: Story 9.3 owns the progress journey.
- [ ] **Step 3: Look at the page by hand** at 360px wide with a job of today: Call, Open map, and three step buttons fit with no sideways scroll. Tap all three steps. Find the `booking.step_saved` event in the trace.
- [ ] **Step 4: Update** the docs. Set `9-2-…: in-progress` when the build starts, and `9-2-…: done` before the merge.
- [ ] **Step 5: Commit** `docs: finish Story 9.2`.

### After the tasks

1. Whole-branch review by an Opus subagent, then the mattpocock code review.
2. `docs/agents/after-story.md`: Understanding Gate, hands-on task, `docs/learning/9-2.md`, glossary.
3. Pull request that closes #137.
