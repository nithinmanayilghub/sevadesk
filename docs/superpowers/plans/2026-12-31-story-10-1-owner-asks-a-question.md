# Story 10.1 — An Owner asks a question and gets exact numbers — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An Owner types a question on `/app/ask` and gets exact numbers from their own Business, also split or compared.

**Architecture:** A new module `assistant` has four steps: hide phone numbers, let the AI fill in a **report request** (one tool call), let code check it, let code count and write the text. Counting lives in `bookings` and `inbox`. The API request does all of it; no database connection is held during the AI call.

**Tech Stack:** FastAPI, SQLAlchemy, Postgres, Redis; Next.js, openapi-fetch, Vitest; the existing AI port (`agent.metered.metered_reply`).

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Epic 10" notes and "Story 10.1"; PRD §4.12 (FR-35 to FR-37). Issue #145.

## Global Constraints

- Owner only: new permission `ask_about_business`. Others: no button, "You don't have access to this page.", API 403.
- `assistant` sits above `agent` in the import order. It uses other modules only through their front doors. Only `demo` may import it.
- The AI never gets a saved Customer name, phone, address, Message, or a User email. It gets: the question (phones hidden), today's date, and the Service list (id and name).
- The AI never writes SQL and never writes a number that the Owner sees.
- No transaction is open during the AI call (AR-4).
- One clock reading per question. Business timezone. A week starts on Monday. A Booking counts on the day its Slot starts.
- Overdue requests count as `expired`, also before the sweep.
- No question text, answer text, or email in a log. Names and numbers of steps only.
- Copy: "value of finished jobs", never "earned" or "revenue".
- Fixed message for every "no AI" case (HTTP 503): `We can't answer questions right now. Please try again later.`
- Too many questions (HTTP 429): `Too many questions. Please try again in a minute.` Limit: 10 per member per 60 s.
- Question: 1 to 500 characters after trimming.
- Time limit for the AI call: 12 s.
- Buttons at least 44px high (`min-h-11`). The page works at 360px. The nav keeps five tabs.
- Out of scope: AI-worded text, saving, follow-ups, "Ask again" (10.2); one Customer (10.3); FakeAI report command and Playwright journey (10.2 asks for them).
- Backend commands run in WSL: `wsl --cd "C:\Books\DataSense Community\Seva Desk\backend" -- bash -lc "uv run …"`. Frontend commands run in PowerShell in `frontend/`.

## Decisions this plan makes

| Decision | Why |
|---|---|
| Hindi template only when the question has a Devanagari letter. Hinglish (Hindi in English letters) gets the English template. | The Agent has the same script rule. A person who types in English letters may not read Devanagari. Code decides it, not the AI. |
| A split lists every active Service or active Technician, also with 0 jobs. | "How many jobs did Ravi do?" needs an answer when Ravi did none. |
| Waiting Booking Requests split by Service only. New Conversations have no split and no Service filter. | A request has no Technician yet. A chat has no Service for sure. |
| "This week" means Monday to Sunday, also the days to come, with "not finished yet". | The Dashboard counts the same week. |
| When Redis is down, the question gets the fixed message, but the Dashboard answers 503 as it did before this story. | `GET /dashboard` counts its polls in Redis (`inbox.count_inbox_poll`). To change that is a separate job. The page and the nav still work. |
| Questions share the 200-per-day AI cap with the Customer chats. | The spec asks for it. Risk: on the demo, all visitors are the same Owner, so one visitor can use up the day's cap in about 20 minutes. Tell the user. |
| `APP_ENV: local` on the local and E2E API also turns on "Demo log-in" there. | It is harmless, and the Groq adapter needs it. |
| AI text without a tool call, an unknown tool, or a bad request = "cannot answer" (HTTP 200). | It is a normal answer, not an error. |

## Review Focus

1. A date range next to a phone number: "01-11-2026 to 05-11-2026" must stay readable, and "+91 (98765) 43210" must be hidden. (Task 4)
2. The month before January, and "last month" on the 31st → the right month, no crash. (Task 2)
3. The AI sends a Service id of another Business, or a made-up id → "cannot answer", no number. (Task 5)
4. The API starts with no AI settings → the Dashboard works; the question gets the fixed message, not a 500. (Task 5)
5. The Owner taps "Ask" twice, or the answer of an old question comes late → one request, one answer. (Task 7)

## Learning tags

| File | Tag |
|---|---|
| `assistant/request.py` (report request + periods), `assistant/report.py` (numbers) | CORE |
| `assistant/understand.py`, `assistant/prompts/ask.v1.md`, `core/masking.py` | CORE |
| `assistant/service.py`, `assistant/router.py`, `accounts/permissions.py` | CORE |
| `bookings/repository.py`, `bookings/service.py` (`booking_totals`) | CORE |
| `evals/assistant_eval.py`, `evals/datasets/assistant.json` | CORE |
| `assistant/wording.py`, `AskView.tsx`, `AskLink.tsx`, `pages.ts` | STANDARD |
| compose files, Terraform, CI step, `openapi.json`, `schema.d.ts` | BOILERPLATE |

---

### Task 1 (CORE): Code can count

**Files:**
- Modify: `backend/app/modules/bookings/repository.py`, `schemas.py`, `service.py` (also its header list); `backend/app/modules/inbox/repository.py` (`count_created_between`), `service.py` (`count_new_conversations`)
- Modify: `backend/app/modules/accounts/schemas.py` (`Permission.ASK_ABOUT_BUSINESS = "ask_about_business"`), `permissions.py` (Owner only); `frontend/openapi.json`, `src/api/schema.d.ts` (the Permission list is in them)
- Test: `backend/tests/integration/test_booking_totals.py` (new), `tests/unit/test_permissions.py`, `tests/integration/test_login.py` (the Owner's exact permission list)

**Interfaces — Produces:**

```python
# bookings/schemas.py
@dataclass(frozen=True)
class BookingTotal:
    """One group of Bookings: same effective state, Service and Technician."""
    state: BookingState
    service_id: uuid.UUID
    technician_membership_id: uuid.UUID | None
    count: int
    price_paise: int  # the sum

# bookings/service.py (Role check: ASK_ABOUT_BUSINESS)
def booking_totals(session, actor, now: datetime, start: datetime | None, end: datetime | None) -> list[BookingTotal]: ...

# inbox/service.py: None = no limit on that side
def count_new_conversations(session, actor, start: datetime | None, end: datetime | None) -> int: ...
```

One query: `GROUP BY` effective state, Service, Technician. The effective state is `case((is_expired(now), "expired"), else_=Booking.state)`: the rule stays in `status.py`. Build this expression ONCE and use the same object in the select and in `group_by`: two copies get different parameter numbers, and Postgres refuses the query. `start`/`end` compare with `starts_at` as `[start, end)`.

- [ ] **Step 1: Failing tests** (use `make_shop`, `book`, `fixed_clock`, `owner_actor` from `booking_helpers.py`)

```python
def test_groups_carry_count_and_price_sum(...):      # 2 completed, 1 cancelled, same Service
    assert {(t.state, t.count, t.price_paise) for t in totals} == {("completed", 2, 99800), ("cancelled", 1, 49900)}

def test_overdue_request_counts_as_expired_before_the_sweep(...):  # requested, expires_at = NOW - HOUR
    assert [(t.state, t.count) for t in totals] == [("expired", 1)]

def test_window_uses_the_slot_start_and_leaves_out_the_end(...):   # Slots at start and at end
    assert sum(t.count for t in totals) == 1

def test_no_limits_count_all_time(...):              # 400 days ago and next week
    assert sum(t.count for t in totals) == 2

def test_staff_cannot_read_totals(...):
    with pytest.raises(Forbidden): ...

def test_new_conversations_without_limits_count_all(...):
    assert count == 2
```

- [ ] **Step 2: Run** `uv run pytest tests/integration/test_booking_totals.py tests/unit/test_permissions.py -v`. Expected: FAIL (`booking_totals` missing).
- [ ] **Step 3: Implement.** Add the permission to `EXPECTED` in `test_permissions.py`.
- [ ] **Step 4: Run** the same, plus `test_dashboard_inbox.py test_dashboard_api.py test_login.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(bookings): count Bookings by state, Service and Technician`. **Checkpoint with the user.**

### Task 2 (CORE): The report request and its dates (pure code)

**Files:**
- Create: `backend/app/modules/assistant/__init__.py`, `request.py`
- Modify: `backend/pyproject.toml` (layer `app.modules.assistant` between `demo` and `agent | dashboard`; a front-door contract for `assistant`: the same forbidden list as `dashboard`, plus `app.modules.dashboard`)
- Test: `backend/tests/unit/test_report_request.py`

**Interfaces — Produces:**

```python
Topic = Literal["completed_jobs", "bookings_by_status", "new_conversations", "waiting_requests"]
Split = Literal["service", "technician"]
PeriodKind = Literal["today", "yesterday", "tomorrow", "this_week", "last_week", "next_week", "this_month",
                     "last_month", "this_year", "last_year", "last_7_days", "last_30_days", "dates"]

class Period(BaseModel, extra="forbid", frozen=True):
    kind: PeriodKind
    start_date: date | None = None   # only with "dates"; both days are included
    end_date: date | None = None

class ReportRequest(BaseModel, extra="forbid", frozen=True):
    topic: Topic
    service_id: uuid.UUID | None = None
    split_by: Split | None = None
    period: Period | None = None       # None = all time (waiting requests: now)
    compare_to: Period | None = None   # needs period

@dataclass(frozen=True)
class DateRange:
    first: date
    last: date   # included

SPLITS: dict[Topic, frozenset[Split]]
def date_range(period: Period, today: date) -> DateRange: ...
```

Rules that raise `ValidationError`: a split not in `SPLITS[topic]`; `service_id` with `new_conversations`; `compare_to` without `period`; `kind="dates"` without both dates, with `start_date > end_date`, or with a year outside 2000 to 2100; dates with another kind. `last_7_days` = today and the 6 days before; `last_30_days` = today and the 29 days before.

- [ ] **Step 1: Failing tests**

```python
@pytest.mark.parametrize(("kind", "first", "last"), [   # today = Wed 2 Dec 2026
    ("today", "2026-12-02", "2026-12-02"), ("yesterday", "2026-12-01", "2026-12-01"),
    ("tomorrow", "2026-12-03", "2026-12-03"), ("this_week", "2026-11-30", "2026-12-06"),
    ("last_week", "2026-11-23", "2026-11-29"), ("next_week", "2026-12-07", "2026-12-13"),
    ("this_month", "2026-12-01", "2026-12-31"), ("last_month", "2026-11-01", "2026-11-30"),
    ("this_year", "2026-01-01", "2026-12-31"), ("last_year", "2025-01-01", "2025-12-31"),
    ("last_7_days", "2026-11-26", "2026-12-02"), ("last_30_days", "2026-11-03", "2026-12-02")])
def test_period_words_become_dates(kind, first, last): ...

def test_monday_and_sunday_are_in_the_same_week(): ...            # both days give the same range
def test_last_month_in_january_is_december(): ...                 # 2027-01-31 -> 2026-12-01..2026-12-31
def test_last_month_on_the_31st_can_be_short(): ...               # 2026-03-31 -> 2026-02-01..2026-02-28

@pytest.mark.parametrize("bad", [...one dict for each rule above, plus an unknown field, an unknown topic...])
def test_bad_request_is_refused(bad):
    with pytest.raises(ValidationError): ReportRequest.model_validate(bad)
```

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_report_request.py -v`. Expected: FAIL (no module).
- [ ] **Step 3: Implement.** Pure code: no session, no clock.
- [ ] **Step 4: Run** the tests and `uv run lint-imports`. Expected: PASS, all contracts kept.
- [ ] **Step 5: Commit** `feat(assistant): the report request and its dates`. **Checkpoint with the user.**

### Task 3 (CORE): Code calculates the report

**Files:**
- Create: `backend/app/modules/assistant/report.py`
- Test: `backend/tests/integration/test_assistant_report.py`

**Interfaces — Produces:**

```python
@dataclass(frozen=True)
class Line:
    label: str | None                 # Service name or User email; None = no Technician
    count: int
    value_paise: int | None           # only for completed_jobs
    by_status: dict[BookingState, int] | None  # only for bookings_by_status

@dataclass(frozen=True)
class PeriodResult:
    period: Period | None
    dates: DateRange | None           # None = all time (waiting requests: now)
    finished: bool                    # dates.last < today; True when dates is None
    count: int
    value_paise: int | None
    by_status: dict[BookingState, int] | None
    lines: tuple[Line, ...]           # empty without a split

@dataclass(frozen=True)
class Report:
    request: ReportRequest
    service_name: str | None
    results: tuple[PeriodResult, ...]  # one, or two for a comparison: period, then compare_to
    count_difference: int | None       # results[0] - results[1]
    value_difference_paise: int | None

class UnknownService(ValueError): ...
def calculate(session: Session, actor: Actor, request: ReportRequest, clock: BusinessClock) -> Report: ...
```

How: the caller reads the clock once and passes it in, so the dates match the day the AI saw. For each period call `booking_totals(…, clock.now, start, end)` and add up in Python. `waiting_requests` = groups with state `requested` (an overdue one is already `expired`). Service names come from `business_service.list_services`; an id not in it raises `UnknownService`. Emails come from `accounts_service.member_emails`. Lines: active Services / active Technicians with 0 too, plus every other one that has a row; with `service_id`, a Service split has only that Service. Order: count, then value, both biggest first, then label. `by_status` keeps the order of `BOOKING_STATES` and leaves out zeros.

- [ ] **Step 1: Failing tests** (`fixed_clock`: now = Mon 30 Nov 2026 00:00 IST; make a second Service with its own Price)

```python
def test_completed_jobs_count_and_value(...):            # completed today, plus a confirmed and a cancelled one
    assert (r.count, r.value_paise) == (1, 49900)
def test_service_filter_counts_only_that_service(...): ...
def test_sunday_2330_ist_is_last_week(...): ...          # this_week 0, last_week 1
def test_split_by_service_is_biggest_first_and_adds_up(...):
    assert [l.count for l in r.lines] == [2, 1]; assert sum(l.value_paise for l in r.lines) == r.value_paise
def test_active_service_without_jobs_is_listed_with_zero(...): ...
def test_split_by_technician_keeps_a_deactivated_one_and_no_technician(...):   # bookings_by_status
    assert None in labels and deactivated.email in labels
def test_compare_gives_both_numbers_and_the_difference(...):   # this_week 1, last_week 3
    assert (a.count, b.count, report.count_difference) == (1, 3, -2); assert a.finished is False and b.finished is True
def test_waiting_requests_now_leave_out_overdue_ones(...): ...
def test_waiting_requests_in_a_period_use_the_slot_day(...): ...
def test_new_conversations_in_a_period(...): ...
def test_service_of_another_business_is_unknown(...):
    with pytest.raises(UnknownService): ...
```

- [ ] **Step 2: Run** `uv run pytest tests/integration/test_assistant_report.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Read only: no lock, no write.
- [ ] **Step 4: Run** again. Expected: PASS.
- [ ] **Step 5: Commit** `feat(assistant): code calculates every number`. **Checkpoint with the user.**

### Task 4 (CORE): The AI understands, code hides and checks

**Files:**
- Modify: `backend/app/core/masking.py` (`hide_phones`)
- Create: `backend/app/modules/assistant/understand.py`, `prompts/ask.v1.md`
- Test: `backend/tests/unit/test_hide_phones.py`, `tests/unit/test_understand.py`

**Interfaces — Produces:**

```python
# core/masking.py
def hide_phones(text: str) -> str:
    """Each phone number in the text becomes "******3210": only the last 4 digits stay."""

# assistant/understand.py
ASK_PROMPT: Prompt                    # version "ask.v1"
REPORT_TOOL: ToolSpec                 # name "make_report"
def understand(ai: AIModel, business_id: uuid.UUID, safe_question: str, services: Sequence[ServiceOut],
               today: date, deadline: float) -> ReportRequest | None: ...
```

`hide_phones`: find each run of digits (any script, `\d`) with up to 3 of these between two digits: any space (`\s`), `(`, `)`, `.`, `,`, `_`, `/`, `-`, and U+2010 to U+2015 (the other dashes). Take real dates out of the run first (`D-M-YYYY` or `YYYY-M-D` with `-`, `.` or `/`, day 1 to 31, month 1 to 12). A short date (`D/M/YY`) counts only when the whole run is one or two of them, so a phone number can never pass as a date. A piece with 10 digits or more is a phone number. It also works when a letter touches the number.

`understand`: one `metered_reply(..., tools=[REPORT_TOOL])` with one `Turn("customer", safe_question)`. It returns `None` ("cannot answer") for: no tool call, another tool name, or a `ValidationError`. `NoAIReply` passes through. The tool's `topic` has one more value, `cannot_answer`, which also gives `None`.

`ask.v1.md` blanks: `{today}` ("Wednesday, 2 December 2026"), `{services}` (`- <id>: <name>` lines, inactive ones too). Rules in it: always call the tool; "jobs done", "earned", "sales", "काम", "कमाई" = `completed_jobs`; period words map to the listed kinds, a named month or day = `dates`; no period in the question = no period; a question about a Technician, also by name, = `split_by: technician`; "which Service" = `split_by: service`; "compare" or "than last month" = `compare_to`; one Customer, advice, forecasts, a status change, or anything else = `cannot_answer`; never guess a Service that is not in the list.

- [ ] **Step 1: Failing tests**

```python
@pytest.mark.parametrize("phone", ["9876543210", "+91 98765 43210", "+91-98765-43210", "098765 43210", "080-2345-3210",
    "+91 (98765) 43210", "98765.43210", "98765 - 43210", "98765, 43210", "98765_43210", "98765\u00a043210", "98765\u201143210", "९८७६५४३२१०", "call9876543210"])
def test_phone_keeps_only_the_last_4_digits(phone): ...           # "3210" (or "३२१०") stays, no run of 5+ digits

@pytest.mark.parametrize("text", ["from 01-11-2026 to 05-11-2026", "2026-11-01 2026-11-30", "1/11/2026 - 7/11/2026",
    "01/11/26 - 07/11/26",     "jobs over 1499", "pin 560001"])
def test_dates_and_short_numbers_stay(text):
    assert hide_phones(text) == text

def test_tool_call_becomes_a_checked_request(...):     # FakeAI(script=[ToolCall("1", "make_report", {...})])
def test_text_answer_other_tool_bad_arguments_and_cannot_answer_give_none(...):   # 4 cases
def test_ai_failure_passes_through(...):               # with pytest.raises(NoAIReply)
def test_prompt_lists_services_and_today(...): ...
```

(Unit tests patch `understand.metered_reply`, so they need no Redis.)

- [ ] **Step 2: Run** both files. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** both files and `tests/unit/test_masking.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(assistant): the AI turns a question into a checked report request`. **Checkpoint with the user.**

### Task 5 (CORE): The endpoint

**Files:**
- Create: `backend/app/modules/assistant/wording.py`, `schemas.py`, `service.py`, `router.py`
- Modify: `backend/app/main.py`, `backend/app/core/settings.py` (comments: the API also uses the AI settings now), `backend/app/modules/agent/adapters/openai_api.py` (a blank key raises `AIConfigError`; check `claude.py` and `groq.py` for the same problem)
- Test: `backend/tests/unit/test_assistant_wording.py`, `tests/integration/test_assistant_api.py`; `tests/integration/test_tenant_isolation.py` (one check), `tests/unit/test_agent_ai.py` (blank key)

**Interfaces — Produces:**

```python
# schemas.py
class AskIn(BaseModel):  question: str            # trimmed, 1 to 500
class AnswerLine(BaseModel):  label: str; text: str        # "AC service", "2 · ₹2,998"
class AnswerPart(BaseModel):  period: str; text: str; lines: list[AnswerLine]
class AnswerOut(BaseModel):
    answered: bool                    # False: "cannot answer", the page shows example questions
    language: Literal["en", "hi"]
    text: str                         # the main sentence (or the "cannot answer" sentence)
    counted: str | None               # "Finished jobs · AC service · by Technician"
    parts: list[AnswerPart]
    note: str | None                  # the final amount can differ

# wording.py (pure)
def language_of(question: str) -> Literal["en", "hi"]: ...      # agent.guardrails.has_devanagari
def cannot_answer(language) -> AnswerOut: ...
def write_answer(report: Report, language) -> AnswerOut: ...

# service.py
ASK_LIMIT, ASK_WINDOW_SECONDS, ASK_DEADLINE_SECONDS = 10, 60, 12.0
def work_out(actor: Actor, safe_question: str, ai: AIModel) -> Report | None: ...   # the evals use this too
def ask(actor: Actor, question: str) -> AnswerOut: ...

# router.py:  POST /api/v1/assistant/questions, operation_id "ask_question", errors 401 403 422 429 503
```

Order in `ask`: Role check → rate limit → `hide_phones` → `get_ai()` → `work_out` → `write_answer`. Order in `work_out`: short transaction 1 (Services, and the ONE clock reading) → closed → AI call → short transaction 2 (`calculate`). The router first calls `session.commit()`: it ends the log-in transaction, so its connection goes back to the pool before the AI call. Nothing may use that session after it (a comment says so). `work_out` enters `tenant_scope(actor.business_id)` itself, because the evals call it with no request around it. `NoAIReply` and `AIConfigError` give the fixed 503. The rate limiter uses the same text when Redis is down. `UnknownService` gives "cannot answer".
One log line, "assistant question finished": `outcome` (`answered`, `cannot_answer`, or the `NoAIReply` reason), `topic`, `split_by`, `compared`.

Copy (English / Hindi). Label and colon, so no plural rules:

| Part | en | hi |
|---|---|---|
| completed_jobs | `Finished jobs: 3. Value of finished jobs: ₹4,497.` | `पूरे हुए काम: 3। पूरे हुए कामों की कीमत: ₹4,497।` |
| bookings_by_status | `Bookings: 5.` (statuses as lines) | `बुकिंग: 5।` |
| new_conversations | `New chats: 7.` | `नई चैट: 7।` |
| waiting_requests | `Waiting booking requests: 2.` | `इंतज़ार में बुकिंग अनुरोध: 2।` |
| no data | `Nothing found for this period.` | `इस अवधि में कुछ नहीं मिला।` |
| difference | `Difference: +2. Difference in value: -₹998.` | `अंतर: +2। कीमत में अंतर: -₹998।` |
| note | `The final amount can differ: each Price is a "starting from" amount.` | `अंतिम रकम अलग हो सकती है: हर कीमत शुरुआती कीमत है।` |
| cannot answer | `I can't answer that question. Try one of these:` | `इस सवाल का जवाब नहीं मिल सकता। इनमें से कोई पूछें:` |
| no Technician | `No Technician` | `कोई तकनीशियन नहीं` |
| period | `This week (30 Nov 2026 – 6 Dec 2026, not finished yet)`, `All time`, `Waiting now` | `इस हफ़्ते (30 नवंबर 2026 – 6 दिसंबर 2026, अभी पूरा नहीं हुआ)`, `अब तक का कुल`, `अभी इंतज़ार में` |

| statuses | `Requested`, `Confirmed`, `Declined`, `Expired`, `Completed`, `Cancelled` | `अनुरोध`, `पक्की`, `मना की गई`, `समय निकल गया`, `पूरी हुई`, `रद्द` |
| `counted` topics | `Finished jobs`, `Bookings by status`, `New chats`, `Waiting booking requests` | `पूरे हुए काम`, `बुकिंग की स्थिति`, `नई चैट`, `इंतज़ार में बुकिंग अनुरोध` |
| `counted` split | `by Service`, `by Technician` | `सर्विस के हिसाब से`, `तकनीशियन के हिसाब से` |
| periods | `Today`, `Yesterday`, `Tomorrow`, `This week`, `Last week`, `Next week`, `This month`, `Last month`, `This year`, `Last year`, `Last 7 days`, `Last 30 days`; `dates` shows only the dates | `आज`, `कल (बीता हुआ)`, `कल (आने वाला)`, `इस हफ़्ते`, `पिछले हफ़्ते`, `अगले हफ़्ते`, `इस महीने`, `पिछले महीने`, `इस साल`, `पिछले साल`, `पिछले 7 दिन`, `पिछले 30 दिन` |

A comparison: `text` is the difference; each part says its own numbers. The difference shows also when one side is empty. When both sides are empty, `text` is the "no data" line.
Money uses `agent.flow.format_rupees` on the amount without its sign, because it breaks on negative numbers; `wording.py` writes `+` or `-` in front. The note shows only for `completed_jobs`.

- [ ] **Step 1: Failing wording tests:** one per table row for both languages; `test_no_answer_says_earned_or_revenue` (every topic); `test_status_lines_are_shown`; `test_zero_result_says_nothing_found_and_has_no_lines`; `test_signed_money` (-₹998, -₹1,498, +₹998, ₹0); `test_comparison_with_one_empty_side_shows_the_difference`.
- [ ] **Step 2: Failing API tests** (patch `assistant.service.get_ai` with a `FakeAI`):

```python
def test_owner_gets_exact_numbers(...):            # 200, "Finished jobs: 1. Value of finished jobs: ₹499."
def test_staff_and_technician_get_403(...): ...    # and the AI is not called
def test_ai_gets_no_saved_personal_data(...):      # a Booking with name, phone, address, a chat Message, two emails;
    ...                                            # a recording AI keeps system + turns + tools; none of them is in it
def test_typed_phone_is_hidden_from_ai_logs_and_spans(...): ...   # caplog + the spans fixture
def test_no_database_connection_is_held_during_the_ai_call(...):  # FakeAI(on_reply=...): engine.pool.checkedout() == 0
@pytest.mark.parametrize("why", ["daily_cap", "monthly_budget", "redis_down", "ai_failed", "too_slow", "no_ai_settings", "no_api_key"])
def test_every_ai_problem_gives_the_one_fixed_message(why, ...): ...   # 503, same text; the Dashboard still answers 200 (not checked for redis_down)
def test_midnight_during_the_ai_call_keeps_the_day_the_ai_saw(...): ...   # FakeAI(on_reply=...) moves _now
def test_eleventh_question_in_a_minute_is_refused(...): ...       # 429 and Retry-After
def test_unknown_service_and_unclear_question_cannot_be_answered(...): ...  # answered False, no digit in the text
def test_blank_and_too_long_question_is_422(...): ...
# test_tenant_isolation.py
def check_ask_question(owners): ...   # B has finished jobs, A has none: A's answer finds nothing; A with B's service_id: cannot answer
```

- [ ] **Step 3: Run** `uv run pytest tests/unit/test_assistant_wording.py tests/integration/test_assistant_api.py -v` and `uv run pytest -m isolation`. Expected: FAIL.
- [ ] **Step 4: Implement**, then run again plus `uv run lint-imports`. Expected: PASS.
- [ ] **Step 5: Regenerate** `frontend/openapi.json` and `schema.d.ts` (the two commands of the CI "OpenAPI drift check").
- [ ] **Step 6: Commit** `feat(assistant): POST /assistant/questions answers an Owner's question`. **Checkpoint with the user.**

### Task 6 (BOILERPLATE): The API gets the AI settings

**Files:**
- Modify: `infra/compose/docker-compose.yml`, `docker-compose.e2e.yml`, `infra/demo/docker-compose.yml`, `infra/terraform/staging/app.tf`, `data.tf` (comment), `tests/app.tftest.hcl`, `infra/terraform/README.md`
- Test: `backend/tests/unit/test_demo_compose.py`

- Local: a shared block `x-ai-env: &ai_env` (`APP_ENV: local`, the AI keys, Langfuse, cap, budget), merged into `backend` and `worker`.
- E2E: `backend` gets the same FakeAI override as `worker` (a shared block). A local `.env` must never turn on a paid AI there.
- Demo: move the AI, Langfuse, cap, and budget lines from `worker` into `&backend_env`, so both get them.
- AWS: `backend_secrets` includes `OPENAI_API_KEY` when it exists; `worker_secrets` goes away.

- [ ] **Step 1: Failing tests:** `test_demo_api_and_worker_run_openai` and `test_demo_needs_its_ai_keys` read `_anchor_block("x-backend")`; new `test_e2e_backend_never_uses_a_paid_ai` (e2e file: `backend` has `AI_PROVIDER: fake` and empty keys, by the shared block); Terraform: REPLACE the assert "Only the worker may get the OpenAI key" (`app.tftest.hcl:304`) with: the backend's `secrets` contain `OPENAI_API_KEY`, never its `environment`. Fix the comment above that run.
- [ ] **Step 2: Run** `uv run pytest tests/unit/test_demo_compose.py`. Expected: FAIL.
- [ ] **Step 3: Implement.** Check with `docker compose config -q` for the three file sets, and `terraform -chdir=infra/terraform/staging test`.
- [ ] **Step 4: Run** again. Expected: PASS. **Commit** `chore(infra): the API gets the AI settings too`.

### Task 7 (STANDARD): The page

**Files:**
- Create: `frontend/src/app/app/ask/page.tsx`, `src/components/AskView.tsx`, `AskLink.tsx`, and their tests
- Modify: `frontend/src/lib/pages.ts` (a third place, `"page"`: no nav link; row `/app/ask`, needs `ask_about_business`), `pages.test.ts`, `src/app/app/page.tsx` (`<AskLink />`)

Behaviour: a labelled text box ("Your question", max 500) and an "Ask" button in a form, so Enter sends. Example questions are buttons: a tap fills the box and moves focus to it; it does not send (a send costs money). One request at a time (a ref, as in `ClosedDaysSettings`). While waiting: "Working it out…" in an `aria-live` region. The answer card shows the asked question, `text`, `counted`, each part with its lines, and `note`, with `lang={language}`. The typed question stays in the box always. An error shows `error.message` in `role="alert"`; a network failure shows the fixed message. `answered: false` shows `text` and the example buttons in that language. Long emails wrap (`break-words`), so 360px has no sideways scroll.

Examples, en: `How many jobs did we finish this week?`, `What was the value of finished jobs last month?`, `Which Service had the most jobs last month?`, `Compare this month with last month`. hi: `इस हफ़्ते कितने काम पूरे हुए?`, `पिछले महीने किस सर्विस के सबसे ज़्यादा काम हुए?`. The first view shows all six.

- [ ] **Step 1: Failing tests** (Vitest, `api` mocked as in `JobsView.test.tsx`)

```ts
test("an example fills the box and does not send")
test("shows the answer with what it counted, the period, the lines and the note")
test("an error keeps the typed question and shows the server's message")
test("a second tap while waiting sends nothing")
test("cannot answer shows examples in the answer's language")
test("AskLink shows only with ask_about_business")
// pages.test.ts: the Owner still has five tabs; Staff and Technician cannot open /app/ask
```

- [ ] **Step 2: Run** `npm test -- AskView AskLink pages`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests, `npm run lint`, `npm run typecheck`, `npm run build`, `npm run check:chat-size`. Expected: PASS; the Chat Page size does not change.
- [ ] **Step 5: Look at the page** in a real browser at 360px, light and dark, with FakeAI (gives "cannot answer") and with a real key if `.env` has one. **Commit** `feat(web): the Ask about your Business page`.

### Task 8 (CORE): 15 Eval questions

**Files:**
- Create: `evals/assistant_eval.py`, `evals/datasets/assistant.json`, `evals/tests/test_assistant_eval.py`
- Modify: `.github/workflows/ci.yml` (`eval` job: one step after the smoke set, the same `if` and `env`; the upload step takes the new result file too), `backend/tests/unit/test_ci_workflow.py`, `evals/README.md`

**Interfaces:** `python -m evals.assistant_eval` → exit 0 (all pass), 1 (a wrong answer), 2 (bad input), 3 (provider unavailable). It uses `eval_world()`, fixes `business_service._now` at Wed 2 Dec 2026 12:00 IST, adds Bookings and chats to the `team` Business straight into the database, and calls `assistant.service.work_out` for each question.

Each case: `{"id", "question", "expect": {"topic", "service", "split_by", "dates", "compare_dates", "count", "value_paise", "lines"}}`. All fields are checked, exactly. `expect: null` = "cannot answer". `dates` compares the real first and last day, so "last month" and "November 2026" both pass.
The 15: 8 English, 7 Hindi or Hinglish (at least 3 in Devanagari). They cover all 4 topics, a Service filter, both splits, a Technician by name, two comparisons, no period, a date, waiting now, and 2 "cannot answer" (a forecast, chats by Technician). No Customer question: Story 10.3 will answer those.
A `NoAIReply("ai_failed")` is tried again after 10, 30, and 60 s (`REPLAY_WAITS`). The first case that uses up its tries ends the run with exit 3, so an outage cannot pass the 30-minute job limit. A wrong answer is never tried again.

- [ ] **Step 1: Failing tests** with a scripted AI, no network: all right → 0; one wrong period → 1, and the line names the case and the field; an AI that always fails → 3 (waits patched to 0); a broken file → 2; `test_dataset_has_15_cases_and_about_half_hindi`; the expected numbers match the seeded rows (each case's own expected request goes through `calculate`).
- [ ] **Step 2: Run** `uv run --project backend pytest evals/tests/test_assistant_eval.py`. Expected: FAIL.
- [ ] **Step 3: Implement.** Then run it on the real AI (`gpt-6-luna`, about 15 calls, under $0.05). Fix `ask.v1.md` until all 15 pass three times in a row.
- [ ] **Step 4: Run** the tests again. Expected: PASS. **Commit** `feat(evals): 15 questions for the Owner Assistant, on every pull request`. **Checkpoint with the user.**

### Task 9 (BOILERPLATE): Docs and finish

- [ ] Update `ARCHITECTURE-SPINE.md` (module table row for `assistant`; "the API also calls the AI, for the Owner's question"; the dependency picture), `docs/learning/glossary.md` if it needs a new word, `sprint-status.yaml` (`epic-10: in-progress`; the story to `done` before merge).
- [ ] Run everything: `uv run pytest`, `uv run --project backend pytest evals/tests`, `ruff check`, `ruff format --check`, `lint-imports`, `npm test`.
- [ ] Whole-branch review by an Opus subagent, then `mattpocock-skills:code-review`, then `docs/agents/after-story.md`, then the PR (closes #145).
