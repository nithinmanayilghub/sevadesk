# Agent architecture v2 (reviewed draft, 2026-12-06)

Status: proposal, reviewed against the code and the BMAD docs. Not approved yet.
Next steps: (1) you answer the "Open decisions" at the end; (2) `bmad-correct-course` updates the
PRD, the epics (Stories 6.4 notes, 6.5–6.7, Epic 7) and the architecture spine (AD-3, AD-7, AD-8,
AD-12, AD-17) to match; (3) the PRs at the end, smallest first.

Idea in one line: keep today's agent (it works and is tested), and make it **cheaper, faster and
more truthful** by letting **code** do every step that does not need language, and the AI only the
words. This is the useful part of Podium's "Jerry" idea, sized for one solo builder.

## Decisions this design rests on

| # | Decision | Why |
|---|---|---|
| D1 | **Act, then speak.** AI call 1 may ask for at most ONE tool. Code runs it. AI call 2 (tools off) writes the reply, seeing the tool's real result. A turn with no tool is 1 call. | The reply is written AFTER the save, so it can never say "Saved your phone" when the save failed. No new port feature: every adapter already does tools and `tool_choice: "none"` (OpenAI words). |
| D2 | **At most 3 AI calls per turn** (act, speak, and one rewrite if the post-check fails). Typical: 1 or 2. Today: up to 5. | AD-8 already says "regenerate once, then hand off". So "max 2" from the old draft could not hold. |
| D3 | **Code fetches the facts before the call** (Services, open days, details still missing, quote and booking status), through front doors, in the read-only Transaction 1. | Removes the `list_services` and `get_working_hours` round trips (each one was a full AI call). |
| D4 | **The step is derived, never stored.** Code works out the step from data that already exists (details, quote, booking). | Like `reply_pending` (AD-7). No `playbook`/`step` columns, no migration, nothing to get out of sync. |
| D5 | **Chips are typed actions run by code.** A tap sends the chip's position; the server copies the real chip from the last Agent Message. Code (not the AI) saves the Service, accepts the Price, or creates the Booking Request. | AD-8 already says only a tap accepts a Price. Code is exact, free, and cannot be prompt-injected. The client never sends a `quote_id` or a Slot. |
| D6 | **One booking playbook + Handoff.** No other playbooks. | The PRD has one flow (UJ-1, UJ-2). Others are not in scope (SM-C3). |
| D7 | **No new agent tables.** Langfuse (per AI call) and one new log line (per turn) are the audit. | A table with chat data would also need the DPDP delete flow (AD-13). Langfuse and Loki already hold cost, tokens and outcomes. |
| D8 | **Budget gate in `metered_reply`**: monthly spend (global), daily calls (per Business, exists), turn limit (per chat). | `metered_reply` is already the ONLY way the agent calls the AI. One place, every call. |

## Diagram

```mermaid
flowchart TD
    MSG([Customer types or taps a chip]) --> SEND[inbox send<br/>save Message · copy the tapped chip<br/>from the last Agent Message]
    SEND -- after commit --> JOB[agent_reply job<br/>Redis lock per chat · 15 s turn]
    JOB --> TX1[Tx 1 read only<br/>history · details · quote · booking<br/>Services · open days · via front doors]
    TX1 --> STEP[Step engine - code<br/>derive the step:<br/>collect · price · slot · sent]
    STEP --> TAP{Newest Message<br/>is a chip tap?}
    TAP -- yes --> ACT[Chip action - code, own short Tx<br/>save Service · accept quote · create request<br/>capacity lock first · 2 s lock timeout]
    ACT --> GATE
    TAP -- no --> GATE{Budget gate<br/>monthly spend · daily calls<br/>chat turn limit}
    GATE -- over a limit --> HO[Handoff copy + start_handoff]
    GATE -- Redis down --> FB[FR-22 fallback + Handoff]
    GATE -- ok --> C1[AI call 1 - no transaction open<br/>tools for this step only:<br/>save_booking_details · hand_off]
    C1 -- hand_off --> HO
    C1 -- text only --> PC
    C1 -- tool call --> RUN[run_tool - own short Tx<br/>2 s lock timeout · idempotent<br/>field error = normal result]
    RUN -- database error --> FB
    RUN -- ok --> NEXT[Code: derive the step again<br/>make the quote if now needed<br/>own short Tx]
    NEXT --> C2[AI call 2 - tools off<br/>sees the tool result + new step]
    C2 --> PC{Post-check - code<br/>no money · no Slot times or dates<br/>not too long}
    PC -- fails the first time --> C3[AI call 3 - tools off<br/>rewrite without that fact]
    C3 --> PC2{Post-check again}
    PC2 -- fails --> HO
    PC2 -- pass --> CH
    PC -- pass --> CH[Chips built by code from the step<br/>Service · Accept price · Slots]
    CH --> TX2[Tx 2 save reply + chips<br/>row lock · dropped if a newer Message<br/>came or a person took over]
    TX2 --> LOG[[agent turn finished log line<br/>no text · calls · cost · outcome]]
    HO --> LOG
    FB --> LOG

    MET[[metered_reply wraps every AI call<br/>time left · budget gate · Langfuse · cost]]
    C1 -.-> MET
    C2 -.-> MET
    C3 -.-> MET
    MET -. AI error or no time left .-> FB

    subgraph EV[Evals - off the chat path]
        GOLD[(Goldens<br/>evals/datasets/golden)] --> RUNR[evals runner<br/>real agent loop · code checks<br/>gates CI]
        RUNR -. local only, telemetry off .-> DE[DeepEval judge metrics<br/>EVAL_BUDGET_USD 0.50]
    end

    classDef gate fill:#fef3c7,stroke:#b45309;
    classDef ai fill:#e0e7ff,stroke:#4338ca;
    classDef fail fill:#fee2e2,stroke:#b91c1c;
    classDef code fill:#dcfce7,stroke:#15803d;
    class GATE,PC,PC2,TAP gate;
    class C1,C2,C3 ai;
    class HO,FB fail;
    class STEP,ACT,RUN,NEXT,CH code;
```

Yellow = code checks. Blue = AI calls (at most 3 per turn). Green = code that does the work.
Red = the safe ends: the Handoff copy or the FR-22 fallback, both followed by a Handoff.

## One turn, step by step (data flow)

1. **Send.** The Customer types, or taps a chip. A tap sends `{body: label, chip: {seq, index}}`.
   `inbox` copies the real chip from the Agent Message with that `seq` (only if it is the newest
   Agent Message) onto the Customer Message's existing `actions` column. A stale or unknown chip is
   ignored: the Message is plain text. After commit, `agent_reply` is enqueued (as today).
2. **Lock.** The job takes the Redis lock per chat; the 15 s turn clock starts (as today).
3. **Transaction 1 (read only).** History (last 30 Messages, and at most a fixed number of
   characters), the details still missing, this Conversation's quote and Booking status, the active
   Services (id, name, minutes; no Price), and which of the next 7 days are open (no times). All
   through front doors. Then the transaction closes.
4. **Step.** Code derives the step: `collect` (details missing) → `price` (no accepted quote) →
   `slot` (accepted quote, no open request) → `sent` (open request). Handoff is the Conversation
   state, as today. An expired request (FR-18a) puts the chat back at `price`.
5. **Chip action (only for a tap).** Code runs it in its own short transaction: save the Service
   (the existing `save_booking_details`), accept the quote, or create the Booking Request (capacity
   lock first). Then code reads the step again.
6. **Budget gate.** Turn limit for this chat (once per turn); then, inside `metered_reply`, for every
   call: time left, monthly spend, daily calls.
7. **AI call 1.** System prompt: fixed rules first, then the Business facts, then the step and what
   is missing. Tools offered: only the ones the step allows (`save_booking_details` while
   collecting; `hand_off` always).
8. **Tool.** If the AI asked for a tool, `run_tool` runs it in its own short transaction (2 s lock
   timeout). A field error ("not a valid mobile number") is a normal result for the AI to read. A
   wrong call (unknown tool, bad arguments) comes back with `is_error=True`. Then code derives the
   step again and, if the details just became complete, creates the quote (own short transaction).
9. **AI call 2** (only if a tool ran): tools off, with the tool's result and the new step. It writes
   the reply.
10. **Post-check (code).** No money amounts, no Slot times or dates (any script, any wording), not
    too long. No Devanagari for a Customer who never wrote Devanagari. On a fail: one rewrite (AI call 3, tools off). A second fail → Handoff.
11. **Chips.** Code builds them from the step: Service chips, the "Accept ₹X" / "No" Price chips,
    or up to 4 Slot chips plus "Other times". The AI never makes a chip.
12. **Transaction 2.** `save_agent_reply` under the row lock (as today). It drops the reply if a
    newer Customer Message came in or a person took over.
13. **Turn log.** One `agent turn finished` log line: step before and after, tool name, number of
    AI calls, total `cost_usd`, outcome or reason. Never text, never personal data (AD-13).
    Langfuse already records each AI call.

### Failure paths

| What went wrong | Reason word | Customer sees | Then |
|---|---|---|---|
| AI error, timeout, refusal, cut-off, bad tool JSON | `ai_failed` | FR-22 copy | Handoff |
| Database error or 2 s lock wait in a tool or chip action | `tool_failed` | FR-22 copy | Handoff; earlier committed saves stay (idempotent) |
| Not enough time left for a call | `deadline` | FR-22 copy | Handoff |
| Lock busy, worker died (guard), enqueue lost | `lock_busy`, `guard`, `enqueue_lost` | FR-22 copy | Handoff (as today) |
| Redis cannot count | `cap_unavailable` | FR-22 copy | Handoff (fail closed, as today) |
| Daily call cap reached | `daily_cap` | Handoff copy | Handoff (as today) |
| **New:** monthly budget reached | `monthly_budget` | Handoff copy | Handoff |
| **New:** chat turn limit reached | `chat_limit` | Handoff copy | Handoff |
| **New:** post-check failed twice | `guardrail` | Handoff copy | Handoff |
| **New:** AI asked for a person (FR-21, FR-19) | `hand_off` + why: `asked_for_person`, `out_of_scope`, `not_understood`, `other_language` | Handoff copy | Handoff (not a failure: INFO log, not WARNING) |
| Newer Customer Message, or a person took over | none | nothing from this job | the newer job answers (as today) |
| A Slot was just taken (`SlotUnavailable`) | none | "Sorry, that time was just taken." + new Slot chips | the turn goes on |

FR-22 copy = "We got your message. The team will reply soon." Handoff copy = "Connecting you to
the team. Someone will reply here." `inbox` keeps the one table "reason → copy"
(`save_fallback_reply` grows a reason list; today it maps only `daily_cap` to the Handoff copy).

## The layers

### Layer 1 — Turn core ("act, then speak")

- **Purpose:** one turn = 1 to 3 AI calls, always on time and within budget.
- **Reuses:** `agent/reply.py` (lock, Transactions 1 and 2, fallback), `agent/turn.py` (the loop),
  `agent/metered.py`, `agent/llm_trace.py`, the AI port `agent/ai.py` and all four adapters
  (`adapters/chat_completions.py` for OpenAI and Groq, `adapters/claude.py`, `adapters/fake.py`
  with its `script`).
- **New:** in `turn.py`, `MAX_TOOL_CALLS` goes from 4 to 1, and a separate `MAX_AI_CALLS = 3`. The
  rewrite call (step 10). A new prompt file `prompts/reply.v3.md` (a changed prompt is a new file;
  `reply.v2.md` stays for old traces).
- **Why not one JSON "structured output" call:** the port has no `response_format`, and each
  provider does it differently (OpenAI JSON schema, Groq per model, Claude its own). A forced
  answer shape also wrote the reply before code checked the save (gap: "Saved your phone" when the
  save failed). Act-then-speak needs no port change and the reply always sees the real result.
  Invalid output is already handled: bad tool JSON → `AIFailed("bad tool arguments")`; bad fields
  → `is_error=True` or a field error.
- **Owner:** `agent`. **Tables:** none.

### Layer 2 — Step engine (the "playbook")

- **Purpose:** code decides what comes next; the AI only words it.
- **Reuses:** `inbox.agent_chat.booking_details` (the per-chat details, migration 0013),
  `bookings` reads (quote and Booking status, Stories 6.5 and 6.6).
- **New:** `agent/flow.py`: one frozen `BookingFlow` (pure: easy to test, no database), built once
  per turn from the facts. The turn asks it for `.step`, `.allowed_tools`, `.chips()` and
  `.prompt_blanks()`, and calls `.after_save(missing)` after a save; callers never work out the
  step themselves (refactor 2026-12-07, was `steps.py` with `current_step`/`chips_for`). One table
  "step → allowed tools": `collect: save_booking_details, hand_off`; `price`, `slot`, `sent: hand_off`.
  Stories 6.5 and 6.6 add the quote and Booking facts to `BookingFlow`.
- **Owner:** `agent`. **Tables:** none. The step is derived, never stored (D4).

### Layer 3 — Facts, tools, and chip actions

- **Purpose:** every fact comes from a front door, before or during the turn (AD-8).
- **Reuses:** `business.service.list_active_services`, `business_clock`, `open_hours`;
  `inbox.agent_chat.save_booking_details` (with its AD-15 lock order and savepoint); `run_tool` in
  `agent/tools.py` (own short transaction, `set_lock_timeout(session, 2)`); the `ServiceChip`
  schema and the note in `inbox/schemas.py` that Story 6.5 turns `ChatAction` into a union.
- **New:**
  - `agent/context.py`: builds the facts in Transaction 1. Only this Conversation's data: never the
    stored name or chats of a Customer matched by phone (AR-10).
  - `agent/tools.py` becomes the one registry: each tool = spec + argument model + handler + the
    steps that allow it. Tools left: `save_booking_details` (exists) and `hand_off` (new, ends the
    turn with a reason). Removed: `list_services`, `get_working_hours` (now facts), and
    `show_service_choices` (now code chips).
  - Chip actions (`agent/chip_actions.py`), each in its own short transaction, each idempotent:
    `service` → `save_booking_details(service_id)`; `accept` → `bookings.accept_quote(quote_id,
    conversation_id)` (a guarded update; refuses an expired or foreign quote); `slot` →
    `bookings.create_request(quote_id, slot, …)` (capacity lock first, `UNIQUE (quote_id)`,
    anti-hoarding inside the lock); `no`, `other_times`, `talk_to_team` (→ Handoff).
  - `bookings.quote_price(service_id, conversation_id)` reuses an open, unexpired quote for the same
    Conversation and Service, so a repeated turn makes no second quote.
  - `inbox`: `SendMessageIn.chip` (seq + index) and the copy step in `receive_message`;
    `ChatAction` becomes `ServiceChip | PriceChip | SlotChip | ActionChip`, picked by `type`.
  - Frontend `ChatPanel.tsx` / `QuickReplies.tsx`: send `chip` with the tap; show the Price chip
    with "Final price after inspection. Parts extra."
- **Owner:** facts and registry: `agent`. Quotes and requests: `bookings`. Chip copy: `inbox`.
- **Tables:** `price_quotes` (owned by `bookings`, Story 6.5, already planned); `bookings.quote_id`
  and the address (Story 6.6, already planned). The tapped chip reuses `messages.actions` (no
  migration).

### Layer 4 — Trainer loop: **deferred**

Not in the PRD, adds an AI call, an Owner screen, a rules table, and a new prompt-injection path
(Owner text inside the system prompt). See "Cut or deferred".

### Layer 5 — Guardrails, budget, and the turn log

- **Purpose:** no invented facts in text, no surprise bills, and a record of each turn.
- **Reuses:** `agent/cap.py` (atomic `INCR` before each call, AD-12), `agent/pricing.py` (the price
  table), the `ai call finished` log line and the Grafana daily cost alert
  (`infra/grafana/agent-cost-alert.md`), Langfuse with masking (`core.masking`).
- **New:**
  - `agent/guardrails.py`: the AD-8 post-check (Story 6.7): money amounts (₹, Rs, rupees, digits in
    any script, number words) and Slot times or dates; a length limit. Pure functions, many small
    tests (English, Devanagari, Hinglish).
  - Monthly budget in `cap.py`, checked in `metered_reply`:
    - One global Redis counter `spend:global:<YYYY-MM>` in **micro-dollars** (whole numbers; no
      floats in Redis). UTC month, like the UTC day of the daily cap (resets 05:30 IST on the 1st).
    - **Reserve first, settle after** (same idea as AD-12's "INCR first"): before the call, add a
      fixed worst-case reserve (max input tokens × input price + max output tokens × output price)
      and compare with the budget. After the call, add (real cost − reserve) from the real token
      usage. A job that dies keeps its reserve counted: it fails safe.
    - At 80 percent, one `agent budget warning` log line per month (a `SET NX` flag key) → a Grafana
      alert. At 100 percent: `NoAIReply("monthly_budget")`.
    - Redis down → `cap_unavailable` (fail closed, as today). Redis loses the counter (wiped) → it
      restarts at 0. Backstops: Valkey AOF persistence (on in the demo), and the OpenAI project
      budget set to the same amount (the provider then refuses calls → `ai_failed` → Handoff).
    - Settings (env vars, one `pydantic-settings` object): `AGENT_MONTHLY_BUDGET_USD` (default 3);
      `AGENT_DAILY_CAP=200` exists. The 80 % warn level is a constant in `cap.py`
      (`BUDGET_WARN_PERCENT`), not an env var: a fixed value needs no config (Story 6.10).
  - Fail closed on an unknown price: today a model missing from `pricing.py` costs $0, so the
    budget could never trip. `get_ai()` refuses to start a paid provider (openai, claude) whose
    model has no price.
  - Token caps: output `AI_MAX_TOKENS` per provider (Claude keeps 4096 for thinking; OpenAI with
    `reasoning_effort: "none"` needs far less); input bounded by the history character limit. Both
    keep the reserve small and true.
  - Chat turn limit: `inbox` counts this Conversation's Agent replies in the last 24 h (derived,
    no new storage); over a fixed constant → `chat_limit`. The per-chat send rate limit stays.
  - The `agent turn finished` log line (step 13).
- **Owner:** `agent` (guardrails, budget); `inbox` (turn count, reason → copy). **Tables:** none.
- **Redis key rule:** `spend:global:<month>` has no `business_id` (the wallet is global). AD-3 must
  list it as an exception, like the SAQ job keys.

## Hard rules kept

| Hard rule | Where the design keeps it |
|---|---|
| Each tool call has its own short transaction | `run_tool` (exists); chip actions and the quote use the same pattern |
| No transaction open during an AI call (AR-4) | Transactions 1 and 2 stay around the AI calls in `reply.py`; every write is its own short transaction |
| AD-15 lock order + 2 s lock timeout | `create_request`: capacity lock first, no inbox lock in that transaction. `accept_quote`: bookings only. Phone and Service saves: `inbox/customer_chats.py` (unchanged). Address and ids are read in Transaction 1, so no later transaction mixes inbox locks before bookings locks |
| Tenant isolation (AD-3), no `sqlalchemy.text` outside `app/core`, Ruff TID251 | All reads and writes through front doors and tenant-scoped repositories; job runs in `tenant_scope(business_id)` from the payload; no raw SQL is needed |
| Tools idempotent; field error = normal result; wrong call = `is_error=True` | `save_booking_details` (exists); `quote_price` reuses an open quote; `accept_quote` guarded update; `UNIQUE (quote_id)` |
| Coverage ≥ 80 % | New code is mostly pure functions (`steps.py`, `guardrails.py`, budget math) with unit tests; one integration test per lock-order flow |
| No new dependency without asking; ask before paid ones; embeddings only if approved | The chat path adds none. DeepEval is listed as an open decision. No embeddings (FAQ cut) |
| Never edit eval thresholds to pass | `evals/golden_baseline.json` and `evals/golden_smoke_baseline.json` rule stays (see `evals/README.md`) |
| Budget ≤ $10/month total; LLM cap; warn 80 %, stop 100 %; per-tenant daily; per-chat turns; token caps; prices in config; cost per turn logged | Layer 5. **But see Open decision 2: the $12 demo droplet alone is over $10** |
| Evals: DeepEval local only, telemetry off, 9 metrics, 30 Goldens, `@pytest.mark.eval`, EVAL_BUDGET_USD 0.50 | "Evals" section below |
| Simplest design, current story only | One playbook, derived step, no new tables, no flag, no trainer, no FAQ |

## Evals (fit with Epic 7)

- **Goldens** live in `evals/datasets/golden/`, in the FR-30 case format (Story 7.1). Fake data
  only, two seeded eval Businesses.
- **CI gate (AD-17, Stories 7.2–7.4):** the existing `evals/runner.py` grows to run the real agent
  loop on a Testcontainers database. Code checks only, so CI needs no judge spend. Hard zero: an
  invented Price or Slot, a request without an accepted Price (SM-3).
- **DeepEval (if approved), local only:** marked `@pytest.mark.eval`, never in the default test
  run. `DEEPEVAL_TELEMETRY_OPT_OUT=YES`, no Confident AI login, Langfuse keys empty during eval
  runs (eval traffic stays out of Langfuse). The judge model goes through our own AI port, so
  `pricing.py` meters it; the run stops when spend reaches `EVAL_BUDGET_USD=0.50`.
- **Suggested 9 metrics** (final list in Story 7.4):
  - 5 code checks (from Story 7.2): detail extraction, correct result and Service, no invented
    Price or Slot, no request without an accepted Price, language match.
  - 4 judge metrics: tone (polite, warm, brief), turn relevancy, role adherence (no promises),
    knowledge retention (does not ask again for a detail already given, FR-16).
- **Temperature 0 (AD-17):** set per model in `agent/ai.py` (`ZERO_TEMPERATURE_MODELS`, Story 7.2). Evals run on OpenAI `gpt-6-luna` (decision 2026-12-14), which accepts 0 with thinking off; Claude models think first and refuse it.
  Smoke cases still run twice.
- **Cut:** DeepEval on production turn records (privacy; AD-17 says evals replay Goldens through
  the real loop).

## Fit with the project

| Part | PRD | Spine | Stories |
|---|---|---|---|
| Act-then-speak core, max 3 calls | NFR-3, NFR-7 | AD-7 (turn), AD-12 | refactor before 6.5 |
| Pre-fetched facts | FR-16, FR-20 | AD-8 | refactor; changes 6.4's AC wording |
| Derived step | FR-16, FR-16a, FR-17, FR-18, FR-18a | AD-7 style (derived state), AD-10 | 6.5, 6.6, 6.9 |
| Typed chips + chip actions | FR-16a, FR-17, FR-18, UX-DR9 | AD-8, AD-9, AD-15, AD-16 | 6.5, 6.6 |
| `hand_off` tool + reasons | FR-19, FR-21, FR-22 | AD-10 | 6.7 |
| Post-check + one rewrite | FR-20, SM-3 | AD-8 | 6.7 |
| Budget gate | NFR-7, SM-6 | AD-12, AD-3 (key) | new small Epic 6 story |
| Turn log | NFR-4, NFR-8 | AD-12, AD-13 | refactor |
| Evals | FR-30, NFR-2, SM-2, SM-3, SM-5 | AD-17 | 7.1–7.4 |
| Staff card, expiry | FR-25, FR-18a | AD-9, AD-10 | 6.8, 6.9 (unchanged) |

### What `bmad-correct-course` must change

1. **AD-8 / AR-13:** facts may be pre-fetched by code through front doors (not only through tools).
   Chip taps are typed, server-copied actions run by code in the job. The model's tools are
   `save_booking_details` and `hand_off`.
2. **AR-12 / AD-7:** "at most 4 tool calls" → "at most 1 tool call and 3 AI calls per turn".
3. **Story 6.4 note:** the `list_services`, `get_working_hours`, and `show_service_choices` tools
   are replaced by facts and code chips.
4. **Story 6.6:** "When the request tool runs" → "When the Slot chip action runs (code)". No free
   Slot in 7 days → the reply says so, with a "Talk to the team" chip (FR-17).
5. **AD-12 / NFR-7 / PRD §10:** add the monthly global budget, the 80 % warning, the chat turn
   limit, fail closed on an unknown price; the daily cap counts AI calls (about 2 per turn).
6. **AD-3:** add `spend:global:<YYYY-MM>` to the key-rule exceptions.
7. **AD-17 / Story 7.4:** CI gate = code checks; the tone judge = DeepEval, local only (if Open
   decision 3 and 4 say so).
8. **Spine module table:** `agent` owns "step engine, context builder, guardrails, budget"; still
   no tables.
9. **project-seed / spine budget lines:** fix the $10 total (Open decision 2); the seed still says
   Haiku for development and Oracle for the demo.
10. **import-linter:** add `app.modules.bookings.slots` to the "agent uses other modules only
    through their front doors" list (it is missing today; `inbox` already forbids it).

## Cut or deferred

| Item from the old draft | Decision | Why |
|---|---|---|
| Trainer loop, versioned tenant rules, rules table, trainer screen | Deferred (P5 "AI business manager" or later) | Not in the PRD; extra AI call; Owner text in the system prompt is a new injection path |
| Knowledge / FAQ table, Postgres full-text, cache | Deferred | Not in the PRD. FR-20 already says: unknown question → "the Business will answer" + Handoff. Full-text search is weak for Hindi and Hinglish |
| Playbooks `lead_qualification`, `follow_up`, `service_request` | Cut | Not in the PRD. `follow_up` needs outbound messages a web chat cannot deliver (P3 WhatsApp, P4 campaigns) |
| `playbook` + `step` columns on the Conversation | Cut | Derived instead (D4) |
| Code-built history summary | Cut | The saved details already are the summary; 30 Messages fit |
| Prompt-caching work | Cut | Keep fixed text first (free). OpenAI caches long prefixes by itself; our prompt is small |
| `agent_audit` table, its retention | Cut | Duplicates Langfuse and the log lines; a chat-data table would need the DPDP delete flow |
| One structured JSON reply per turn | Replaced by act-then-speak | No port change; truthful replies (D1) |
| Reply checks for "personal data" and "disclosures" | Cut | Not defined in the PRD; the AD-8 post-check is the required one |
| Per-Business monthly budget | Cut | The wallet is global; the daily cap per Business already gives fairness |
| Owner screens: budget warning, trainer, FAQ | Cut | Budget warning is a Grafana alert (the builder is the operator) |
| Feature flag, old and new loop side by side | Cut | No real customers on the demo; evals do not exist until Epic 7; two loops double the tests. Safety net: today's integration tests (`tests/integration/test_agent_reply.py`, `test_agent_tools.py`, `test_booking_details.py`) must pass unchanged in meaning, plus `git revert` |
| DeepEval reading production turn records | Cut | Privacy; evals replay Goldens (AD-17) |

## Open decisions for the user

1. **Turn shape. DECIDED 2026-12-06: (a) act-then-speak.** (a) Act-then-speak, max 3 calls, typical 1–2 (this doc); or (b) the old draft's
   one JSON call. **Recommend (a):** no port change, truthful by construction, reuses all tests.
   Extra cost of a second call on `gpt-6-luna` is about $0.0003 a turn.
2. **Budget numbers. DECIDED 2026-12-06: keep the $12 droplet as a written exception to the $10 rule;
   `AGENT_MONTHLY_BUDGET_USD=3`, and the OpenAI project budget set to $3 too (about $15/month total).**
   The demo droplet is $12/month (spine, "Demo host"), so "≤ $10 total
   including hosting" is already broken before any AI spend; $8 of AI on top makes $20.
   **Recommend:** set `AGENT_MONTHLY_BUDGET_USD=3` (the seed's "$2–5 AI" range) and the OpenAI
   project budget to the same, and decide hosting separately (move back to a ₹0 host, or accept
   the droplet as a written exception to the $10 rule).
3. **DeepEval. DECIDED 2026-12-06: approved, local only** (telemetry off, no Confident AI login,
   judge through our adapter, ≤ $0.50 a run, not in CI). **DeepEval** (new dependency, free and open source; judge calls are paid, ≤ $0.50 a run).
   **Recommend: approve**, local only, judge = OpenAI `gpt-6-luna` through our adapter (key exists,
   no training on API data, fake data only).
4. **DECIDED 2026-12-06: tone judge local only** (follows from decision 3). **Tone judge in CI (Story 7.4 as written) or local only.** **Recommend local only:** CI keeps the
   free code checks as the gate; this matches your "DeepEval local only" rule. Needs the AD-17 edit.
5. **Order. DECIDED 2026-12-06: refactor the core first, then 6.5–6.7.** Refactor the core before Story 6.5, or build 6.5–6.7 on today's loop. **Recommend
   refactor first:** 6.5 and 6.6 need the step engine and chip actions; building them twice wastes
   a story.

## PR order (smallest first)

| # | PR | One sentence | Risk |
|---|---|---|---|
| 0 | `bmad-correct-course` (docs only) | Apply "What must change" to the PRD, epics and spine. | None |
| 1 | Budget gate (new small story) | Monthly global spend with reserve-then-settle, 80 % warning line, `monthly_budget` and `chat_limit` reasons, fail closed on an unknown price, per-provider output token cap. | Low: inside `metered.py` / `cap.py` / `inbox` copy table |
| 2 | Core refactor | Pre-fetched facts, derived step, `MAX_TOOL_CALLS=1` and `MAX_AI_CALLS=3`, code Service chips, `reply.v3.md`, turn log line; same behaviour as Story 6.4. | Medium: the new prompt can change the model's behaviour; check by hand on Groq with fake data |
| 3 | Story 6.5 Price | `price_quotes`, quote by code when details are complete, `PriceChip`, typed chip taps (`seq` + `index`), accept in code. | Medium: new table, a chip-forging test, a lock-order test (accept vs Customer delete) |
| 4 | Story 6.6 Slots | Slot chips, `create_request` from the Slot tap (capacity lock first), `SlotUnavailable` retry, Booking status in the snapshot. **Done 2026-12-08:** `SlotChip`, the `sent` step, `agent/requests.py`, `reply.v5.md`, `ChatSnapshot.booking_state`; anti-hoarding limits chat 1, browser 2, IP hash 10. | High: capacity lock, anti-hoarding, lock order; one integration test per flow |
| 5 | Story 6.7 Guardrails | `hand_off` tool and reasons, post-check with one rewrite, other-language Handoff. **Done 2026-12-09:** `agent/guardrails.py` (`check_reply`, `other_script`), `HANDOFF_REASONS` and `NoAIReply.why` (logged as `handoff_reason`), `rewrite.v1.md`, `reply.v6.md`, reason `guardrail`. | Medium: false alarms on numbers in Hindi; many small tests |
| 6 | Stories 6.8, 6.9 | Unchanged from the epics. | As planned |
| 7 | Epic 7 | Goldens, real-loop code checks in CI, baseline; then the local DeepEval judge (if approved). | Low to medium: judge cost stays under `EVAL_BUDGET_USD` |
