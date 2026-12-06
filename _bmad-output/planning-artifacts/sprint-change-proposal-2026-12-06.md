# Sprint Change Proposal — Agent architecture v2 (2026-12-06)

- **Trigger:** the agent redesign in `docs/agent-architecture-v2.md` (Opus review, 2026-12-06).
- **Mode:** Batch. **Status:** APPROVED by the builder 2026-12-06 and applied in PR 0 (branch `docs/agent-architecture-v2`).
- **Scope class:** Moderate (two new stories, changed acceptance criteria, spine and PRD edits; no rollback).

## 1. Issue summary

**Problem.** The Agent works (Story 6.4 is merged), but the builder wants a more capable, cheaper, and more
truthful Agent before the money and booking stories (6.5–6.7). Today's turn is a tool loop: up to 4 tool
calls and 5 AI calls. Facts such as Services and Working Hours cost a full AI call each. The model can
claim a result before code has checked it.

**Type.** A failed approach that needs a different solution, plus a new requirement (a monthly AI budget).

**Evidence.**
- `agent/turn.py:12-13`: up to 5 AI calls per turn. A typical turn uses 2–3.
- Story 6.4 needed three fixes for replies that claimed things that were not true: `CHIPS_RESULT`,
  `NO_SERVICE_RESULT`, and commit `98dd8fa` ("no 'buttons will show' when a Business has no active Services").
- `agent/pricing.py:16`: an unknown model costs $0, so no budget could ever stop it.
- The spine ("Demo host") says the droplet costs $12/month, so "total < $10" is already broken.

**Decisions taken (2026-12-06, by the builder):**
1. Act, then speak. At most 1 tool call and at most 3 AI calls per turn (usually 1–2).
2. Keep the $12 droplet as a written exception to the $10 rule. AI cap `AGENT_MONTHLY_BUDGET_USD=3`,
   and the OpenAI project budget is also $3. The total is about $15/month.
3. DeepEval is approved, local only: telemetry off, no Confident AI login, at most $0.50 per run, not in CI.
4. The tone judge runs locally only. The CI gate uses code checks only.
5. The core refactor comes before Story 6.5.

## 2. Impact analysis

### Checklist results

| Item | Status | Note |
|---|---|---|
| 1.1 Trigger story | [x] | Story 6.4 (done): the tool loop, wrong-claim fixes, and cost per turn |
| 1.2 Problem type | [x] | Failed approach + new requirement (monthly budget) |
| 1.3 Evidence | [x] | See section 1 |
| 2.1 Current epic (6) | [!] | It can still be completed. It needs 2 new stories before 6.5, and new acceptance criteria in 6.5–6.7 |
| 2.2 Epic-level changes | [!] | Epic 6: add Stories 6.10 and 6.11. Epic 7: change Story 7.4 |
| 2.3 Future epics | [x] | Epic 8: no change. The demo seed still reuses the eval data (Story 7.1) |
| 2.4 Obsolete or new epics | [N/A] | No epic is removed. No new epic |
| 2.5 Order | [!] | 6.10 → 6.11 → 6.5 → 6.6 → 6.7 → 6.8 → 6.9 |
| 3.1 PRD | [!] | NFR-2, NFR-7, SM-6. The MVP stays the same |
| 3.2 Architecture | [!] | AD-3, AD-7, AD-8, AD-12, AD-17, the module table, Deployment, Stack (DeepEval) |
| 3.3 UX | [x] | No screen changes. Chips look the same. A "Talk to the team" chip is added (6.6, 6.7) |
| 3.4 Other artifacts | [!] | `project-seed.md` budget lines, `pyproject.toml` import-linter rule, `sprint-status.yaml`, 2 new GitHub issues |
| 4.1 Direct adjustment | Viable | Effort: Medium. Risk: Medium |
| 4.2 Rollback | Not viable | Story 6.4 code is reused, not reverted |
| 4.3 MVP review | Not needed | No FR is removed. No scope cut from the PRD |

### Epic impact
- **Epic 6:** two new stories go in front of 6.5. Stories 6.5, 6.6, and 6.7 get new acceptance criteria
  because chips become typed actions run by code. Stories 6.8 and 6.9 do not change.
- **Epic 7:** Story 7.4 changes (tone judge local only, DeepEval). Stories 7.1–7.3 only get the
  Goldens folder path.

### Technical impact
- No new tables beyond the ones already planned (`price_quotes` in 6.5, `bookings.quote_id` in 6.6).
- No change to the AI port. One new Redis key: `spend:global:<YYYY-MM>`.
- New dependency: `deepeval` (dev group only, Story 7.4).

## 3. Recommended approach

**Direct adjustment (Option 1).** Add two stories in Epic 6 and change the acceptance criteria of later
stories. Story 6.4's code stays, and the refactor reuses it. The MVP scope does not change.

- **Effort:** Medium (2 new stories, about the size of Story 6.3 and Story 6.4).
- **Risk:** Medium. A new prompt can change the model's replies. To control this, Story 6.11 keeps
  today's integration tests (with the same meaning) and checks the replies by hand on Groq with fake data.
- **Timeline:** about 2 stories later than planned. Stories 6.5–6.7 then get smaller.
- **Alternatives rejected:** one structured JSON call (the AI port has no `response_format`, and the
  reply would be written before code checks the save), and a feature flag that keeps two loops
  (twice the tests, and there are no real users on the demo).

## 4. Detailed change proposals

### 4.1 Stories (`_bmad-output/planning-artifacts/epics.md`)

**S1 — New Story 6.10 (insert after Story 6.4).**

```
### Story 6.10: A monthly AI budget stops surprise bills

As the builder,
I want a hard monthly limit on AI spend, with an early warning,
So that the demo can never cost more than I planned.

Acceptance Criteria:

Given any AI call (the Agent, or later the eval judge through our adapter)
When metered_reply runs it
Then it first adds a worst-case reserve to the global Redis counter spend:global:<YYYY-MM>
  (micro-dollars, UTC month), compares it with AGENT_MONTHLY_BUDGET_USD (default 3),
  and after the call corrects the counter with the real cost from token usage (NFR-7, AR-17)

Given spend reaches 80 % of the budget
When the next call is counted
Then one "agent budget warning" log line is written once per month, and a Grafana alert fires on it

Given spend reaches 100 %
When a turn needs an AI call
Then no call is made; the Customer sees the Handoff copy and the Conversation hands off (reason monthly_budget)

Given one Conversation already has the fixed maximum of Agent replies in the last 24 h
When a new turn starts
Then no AI call is made, and the Conversation hands off (reason chat_limit)

Given a paid provider (openai, claude) whose model has no price in pricing.py
When the app starts
Then get_ai() refuses to start (fail closed)

Given each provider
When an AI call is made
Then it has a maximum output token limit set in config (AI_MAX_TOKENS per provider)

Given Redis cannot count
When a call is checked
Then the turn falls back with cap_unavailable (fail closed, as today)

Given the reason → copy table in inbox
When a fallback is saved
Then daily_cap, monthly_budget, chat_limit, and guardrail show the Handoff copy; all other reasons show the FR-22 copy
```

**S2 — New Story 6.11 (insert after Story 6.10).**

```
### Story 6.11: The Agent acts, then speaks

As a Customer,
I want replies that are quick and always match what really happened,
So that I can trust what the assistant tells me.

Acceptance Criteria:

Given a turn
When the job starts
Then Transaction 1 reads, through front doors only: the history (last 30 Messages, capped in characters),
  the details still missing, the active Services (no Price), and which of the next 7 days are open (no times) (AR-13)

Given the facts
When code works out the step
Then the step (collect, price, slot, sent) is derived from saved data and never stored

Given AI call 1
When the model answers
Then it may ask for at most one tool, and only a tool allowed for the step
  (collect: save_booking_details, hand_off; other steps: hand_off) (AR-12, AR-13)

Given a tool ran
When the reply is written
Then AI call 2 runs with tools off and sees the tool's real result; a turn makes at most 3 AI calls (AR-12)

Given a field error such as "not a valid mobile number"
When the tool returns
Then it is a normal result that the reply can use; a wrong call (unknown tool, bad arguments) has is_error=True

Given the step is collect and the Service is missing
When the reply is saved
Then code (not the model) adds the Service chips (UX-DR9)

Given the tools list_services, get_working_hours, and show_service_choices
When this story is done
Then they are removed: facts come from Transaction 1, and chips from code

Given a turn ends
When it is logged
Then one "agent turn finished" log line holds the step before and after, the tool name, the number of AI calls,
  the total cost_usd, and the outcome; never message text or personal data (AR-11, AR-17)

Given the Story 6.4 integration tests
When this story is done
Then they still pass with the same meaning, and the new prompt is a new file (prompts/reply.v3.md)
```

**S3 — Story 6.4 (done): add a note only. Its acceptance criteria stay as history.**

OLD: (no note)
NEW: `**Changed by Story 6.11 (2026-12-06):** facts are read before the AI call, not through the list_services and get_working_hours tools; Service chips are built by code; at most 1 tool call per turn.`
Why: Story 6.4 was built and merged. Its acceptance criteria stay as written, and the note points to the change.

**S4 — Story 6.5, acceptance criteria 1 and 3.**

OLD: `**Given** the Customer chose a Service **When** the Agent calls the quote tool **Then** bookings.quote_price(service_id) stores a quote…`
NEW: `**Given** all details are saved and the step becomes price **When** code (not the model) runs it in its own short transaction **Then** bookings.quote_price(service_id, conversation_id) stores a quote…, or reuses an open, unexpired quote for the same Conversation and Service (idempotent)`

OLD: `**Then** it records the acceptance directly, with no tool call; the model can never mark a quote accepted (AR-13)`
NEW: `**Then** the tap sends only the chip's Message seq and index; inbox copies the real chip from the newest Agent Message (a stale or unknown chip is plain text); the job then runs bookings.accept_quote in its own short transaction, with no tool call; the client never sends a quote_id or an amount (AR-13)`
**And add:** `ChatAction becomes a union picked by type: ServiceChip | PriceChip | SlotChip | ActionChip.`
Why: a tap that wrote quotes inside the send transaction would lock Conversations before quotes, the
reverse of the Customer-delete order. That can deadlock (AD-15).

**S5 — Story 6.6, acceptance criteria 1, 2, and 3.**

OLD: `**Then** it calls the free-Slots tool and the server shows at most 4 Slot chips…`
NEW: `**Then** code reads the free Slots through bookings and the server shows at most 4 Slot chips…`

OLD: `**Then** it says so and offers a Handoff (FR-17)`
NEW: `**Then** it says so and shows a "Talk to the team" chip (FR-17)`

OLD: `**When** the request tool runs`
NEW: `**When** the Slot chip action runs (code, in the job, in its own short transaction, capacity lock first)`
Why: the model never books. Code does, so no prompt injection can book a Slot.

**S6 — Story 6.7, acceptance criterion 3.**

OLD: `**Then** it says "Connecting you to the team…" and calls inbox.start_handoff…`
NEW: `**Then** it calls the hand_off tool with a reason (asked_for_person, out_of_scope, not_understood, other_language); code sends "Connecting you to the team. Someone will reply here." and calls inbox.start_handoff… A post-check that fails twice hands off with reason guardrail.`

**S7 — Story 7.4, acceptance criteria 1 and 2.**

OLD: `**Given** the code checks pass for a case **When** the LLM judge runs **Then** it scores tone…`
NEW: `**Given** the code checks pass for a case **When** the builder runs the local eval (pytest -m eval) **Then** DeepEval judge metrics score tone, turn relevancy, role adherence, and knowledge retention, with the judge called through our AI adapter; DEEPEVAL_TELEMETRY_OPT_OUT=YES, no Confident AI login, Langfuse keys empty; the run stops at EVAL_BUDGET_USD=0.50. This never runs in CI.`

OLD: `**Then** it replaces the P0 placeholder with the smoke set, run with Claude's cheap model…`
NEW: `**Then** it replaces the P0 placeholder with the smoke set of code checks, run with Claude's cheap model… (no judge in CI)`
Why: decisions 3 and 4.

**S8 — Stories 7.1–7.3:** add `Goldens live in evals/datasets/golden/.` to Story 7.1. No other change.

**S9 — Epic 7 intro:** add `The 9 metrics: 5 code checks (Story 7.2) and 4 local judge metrics (Story 7.4).`

### 4.2 Requirements list in `epics.md` and the PRD

**R1 — NFR-7 (PRD line 295 and `epics.md` line 84).**

OLD (PRD): `Total running cost stays under $10 a month. Each Business has a daily cap on Agent replies… The cap counts AI calls: one call per reply until Story 6.4 adds tools, which must decide how tool calls count. Monthly spending limits are set in the AWS, Anthropic and OpenAI consoles.`
NEW (PRD): `Total running cost stays under $10 a month, except the demo droplet ($12/month, written exception, 2026-12-06), for about $15 in all. A global monthly AI budget (default $3) warns at 80 % and stops at 100 % with a Handoff. Each Business has a daily cap on AI calls (200 on demo); each Conversation has a turn limit. A turn makes at most 3 AI calls (usually 1–2). Prices live in config, and a paid model without a price refuses to start. Spending limits are also set in the AWS, Anthropic and OpenAI consoles (OpenAI: $3).`
`epics.md` NFR-7: the same, plus `Story 6.4's "at most 5 AI calls" is replaced by Story 6.11's "at most 3".`

**R2 — NFR-2 (PRD line 290 and `epics.md` line 79).**

OLD: `An LLM-as-judge checks tone. A score drop blocks the merge.`
NEW: `An LLM judge (DeepEval, local only) checks tone and three more quality metrics. In CI, a drop in a code check blocks the merge.`

**R3 — SM-6 (PRD line 333).**
OLD: `monthly running cost under $10, checked each month.`
NEW: `monthly running cost under $10 plus the written droplet exception (about $15), checked each month; AI spend under the monthly budget.`

**R4 — AR-12, AR-13, AR-17, AR-18 in `epics.md`:** the same edits as A2, A3, A5, and A6 below, in short form.
Also add the new reasons `monthly_budget`, `chat_limit`, `guardrail`, and `hand_off` next to FR-22.

### 4.3 Architecture spine (`ARCHITECTURE-SPINE.md`)

**A1 — AD-3, Redis key rule (line 73).** Add after the SAQ exception:
`Exception: the monthly AI budget key spend:global:<YYYY-MM> has no business_id, because the wallet is global (decided 2026-12-06).`

**A2 — AD-7, turn deadline (line 102).**
OLD: `…and at most 4 tool calls.`
NEW: `…at most 1 tool call and at most 3 AI calls: act (may ask for one tool), speak (tools off, sees the real result), and one rewrite if the post-check fails (Story 6.11).`

**A3 — AD-8 (lines 109–118).**
OLD title: `The agent gets facts only from tools; money never comes from the model`
NEW title: `The agent gets facts only through front doors; money never comes from the model`
OLD rule 1: `The agent reads Services, Working Hours, and free Slots, and acts, only through tools whose handlers call other modules' front doors. It runs tool calls one at a time.`
NEW rule 1: `Code reads Services, open days, details, quote, and Booking status through front doors in the job's read-only Transaction 1, before the AI call. The model's only tools are save_booking_details and hand_off, offered per step. Chip taps (Service, Accept, Slot, Talk to the team) are typed actions: inbox copies the real chip from the newest Agent Message, and code runs the action in the job, each in its own short transaction. The model never writes quotes or Bookings.`
Rule 2: replace `the server records the acceptance directly, with no tool call` with `code in the job records the acceptance (bookings.accept_quote), with no tool call`.

**A4 — Module table (line 32).**
OLD: `prompts, tool definitions, agent loop, daily cap; AI port…`
NEW: `prompts, tool registry, turn (act then speak), step engine, context builder, post-check, daily cap and monthly budget; AI port… (still no tables)`

**A5 — AD-12 (line 150).** Add:
`A global monthly budget (Redis spend:global:<YYYY-MM>, micro-dollars, UTC month) is reserved before each call and settled after it from real token usage; 80 % → one warning log line and a Grafana alert; 100 % → Handoff (monthly_budget). A paid model with no price refuses to start. Each turn writes one "agent turn finished" log line (no text).`

**A6 — AD-17 (line 182).**
OLD: `Code checks run first; an LLM judge scores tone.`
NEW: `CI gates on code checks only. LLM judge metrics (tone, relevancy, role adherence, knowledge retention) run with DeepEval, locally only, telemetry off, judge through our AI adapter, at most EVAL_BUDGET_USD 0.50 per run. Temperature 0 is checked per model in Story 7.2 (some reasoning models refuse it).`

**A7 — Deployment, Operations (line 307).** Add: `Monthly AI budget warning alert (80 %). OpenAI project budget $3.`

**A8 — Stack table.** Add: `deepeval | (pinned in Story 7.4, dev group only)`.

**A9 — Import-linter.** Add `app.modules.bookings.slots` to the list that `agent` may not import (it must use the `bookings` front door). This is a `pyproject.toml` change, done in Story 6.11.

### 4.4 Project seed (`docs/project-seed.md`)

**P1 — Budget section (lines 60–91).**
- Line 60: `### Budget: under $10/month total (hard constraint)` → add `Written exception (2026-12-06): the demo droplet costs $12/month, so the total is about $15 (droplet + AI budget $3).`
- Lines 63–66, 89, 91: `Oracle Cloud Always Free` → `DigitalOcean droplet, $12/month (AR-24, 2026-11-12); Oracle Always Free is the ₹0 fallback`.
- Line 81: `Use a cheaper Claude model (Haiku) for development…` → `Use Groq (free, fake data) for development, OpenAI gpt-6-luna on the demo, Claude's cheap model for CI evals.`
- Line 85: `AI API budget: about $2–5/month for light use.` → `AI API budget: $3/month, enforced in code (Story 6.10) and in the OpenAI console.`

### 4.5 UX (`EXPERIENCE.md`)

No change to screens. UX-DR9 chips look the same. The "Talk to the team" chip uses the existing pill style.
The note goes into Story 6.6 (S5), not into the UX file.

## 5. Implementation handoff

**Scope: Moderate.** The backlog changes; no replan by PM or Architect is needed.

| Who | Does what |
|---|---|
| Developer (this session), PR 0 | Apply sections 4.1–4.4 to the docs. Update `sprint-status.yaml` (add `6-10-…` and `6-11-…` as backlog, after 6-4). Commit `docs/agent-architecture-v2.md`. Open GitHub issues for Stories 6.10 and 6.11 in the Epic 6 milestone. |
| Developer, next stories | Story 6.10, then Story 6.11, then 6.5 → 6.9, then Epic 7. Each follows TDD, the Learning Protocol, and the Definition of Done. |
| Builder | Set the OpenAI project budget to $3 in the OpenAI dashboard (only you can do this). |

**Success criteria for PR 0:**
- The PRD, epics, spine, and seed agree with `docs/agent-architecture-v2.md`.
- No text anywhere still says "at most 4 tool calls" as the current rule.
- `sprint-status.yaml` lists 6.10 and 6.11 before 6.5.
- CI is green (docs only).
