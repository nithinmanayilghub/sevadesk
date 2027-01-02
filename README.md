# SevaDesk

**An AI front desk for small Indian home-service businesses.**

A plumber or an AC technician is busy on a job and misses a message. A missed message is often a lost customer. SevaDesk answers for them. An AI **Agent** chats with the customer in English, Hindi, or Hinglish, collects the job details, shows the price, offers free times, and sends a booking request. The owner confirms it with one tap.

> **Hinglish** = Hindi written in English letters ("AC service karwana hai").

| Who | What they do in SevaDesk |
|---|---|
| **Customer** | Chats on the business's Chat Page. Taps buttons for the Service, the Price, and a time. |
| **Owner** | Signs up, sets Services and prices, confirms bookings, and sees the dashboard. |
| **Staff** | Reads the shared Inbox. Takes over a chat from the Agent when needed. |
| **Agent (AI)** | Talks to the customer. Never decides prices or times; the code does. |

---

## Contents

1. [How it works in 30 seconds](#how-it-works-in-30-seconds)
2. [System architecture](#system-architecture)
3. [The agentic layer](#the-agentic-layer) ← the heart of the project
4. [Safety rails](#safety-rails)
5. [Evals: testing the AI](#evals-testing-the-ai)
6. [Tech stack](#tech-stack)
7. [Repository map](#repository-map)
8. [Run it locally](#run-it-locally)
9. [Tests](#tests)
10. [CI and deploy](#ci-and-deploy)
11. [Observability](#observability)
12. [Health checks](#health-checks)

---

## How it works in 30 seconds

```mermaid
sequenceDiagram
    actor C as Customer
    participant A as Agent (AI + code)
    actor O as Owner
    C->>A: "My AC is not cooling. I'm Riya, 98765 00001, Pune."
    A->>C: Saves the details. Asks which Service. Shows Service buttons.
    C->>A: Taps "AC gas refill"
    A->>C: Shows the Price button "Accept ₹2,499"
    C->>A: Taps Accept
    A->>C: Shows free times as buttons
    C->>A: Taps "Tomorrow 10:00 am"
    A->>O: Booking request in the Inbox
    O->>C: Confirms. The chat shows "Confirmed".
```

**The key idea:** the AI only *talks*. The **code** owns every fact (prices, times, booking rules). The AI never sees a price and can never book a time by itself.

---

## System architecture

```mermaid
flowchart LR
    subgraph Browser
        CP["Chat Page<br/>(customer)"]
        APP["Business app<br/>Inbox · Jobs · Calendar · Settings"]
    end

    CADDY["Caddy<br/>front door, HTTPS"]

    subgraph Server["Our code (Docker containers)"]
        FE["Frontend<br/>Next.js"]
        API["Backend API<br/>FastAPI"]
        W["Worker<br/>background jobs"]
    end

    subgraph Data
        PG[("Postgres<br/>all business data")]
        VK[("Valkey<br/>job queue, locks,<br/>cost counters")]
    end

    AI["AI provider<br/>OpenAI · Groq · Claude · Fake"]

    subgraph Watch["Observability"]
        OT["OpenTelemetry<br/>collector"]
        GF["Grafana<br/>logs + traces"]
        LF["Langfuse<br/>AI calls"]
    end

    CP & APP -->|"poll every 1.5–5 s"| CADDY
    CADDY --> FE
    CADDY -->|/api| API
    API --> PG
    API -->|"queue agent_reply job"| VK
    VK --> W
    W --> PG
    W ==>|"the agentic layer"| AI
    API & W --> OT --> GF
    W -.->|"masked text"| LF
```

**How one customer message travels:**

1. The customer types a message. The Chat Page sends it to the **API**.
2. The API saves it in **Postgres** and puts an `agent_reply` job in the **Valkey** queue. It answers at once, so the page never waits for the AI.
3. The **Worker** takes the job and runs the **Agent** (see the next section).
4. The Worker saves the reply. The Chat Page asks for news every 1.5 s (polling) and shows it.

**Why a worker?** An AI call can take seconds. A web request must stay fast. So the slow work happens in the background.

### Multi-tenant by design

Many businesses share one app. This is called **multi-tenancy**.

- Every table has a `business_id`.
- Code runs inside `tenant_scope(business_id)`. Repositories (the only code that reads tables) add the business filter every time.
- A short, audited allow-list (`SYSTEM_SCOPE_CALLERS` in `backend/app/core/tenancy.py`) may look across businesses, for example to check that a sign-up email is new.
- Tests check that one business can never see another business's data.

### Backend modules

The backend is one app split into modules. Each module may only use the ones below it. A CI check (`import-linter`) blocks any import that breaks this rule.

```mermaid
flowchart LR
    agent --> inbox --> bookings --> business --> accounts --> core
```

| Module | Owns |
|---|---|
| `agent` | The AI turn: prompts, tools, booking flow, guardrails, cost limits |
| `inbox` | Conversations, Messages, hand-off to a person |
| `bookings` | Price quotes, free times (Slots), Booking Requests |
| `business` | The Business, its Services, prices, and working hours |
| `accounts` | Users, sign-up, log-in, roles (owner, staff, technician) |
| `core` | Database, settings, tenancy, logging, masking |

---

## The agentic layer

An **agent** is an AI that can *act*, not only talk. Our Agent acts through **tools**: functions the AI may *ask* our code to run. The AI never runs code itself.

The Agent lives in `backend/app/modules/agent/`. It has one strict design rule:

> **Code decides. The AI words it.**

### 1. The booking flow: code knows the step

Each chat is always at one **step**. The code works it out from saved data on every turn. The step is never stored, so it can never be out of date.

```mermaid
stateDiagram-v2
    direction LR
    [*] --> collect
    collect --> price: all 5 details saved
    price --> slot: customer taps Accept
    slot --> sent: customer taps a time
    sent --> [*]: team confirms
    sent --> collect: a closed booking,<br/>then a new job (start_new_booking)

    note right of collect
        name, phone, address,
        problem, Service
    end note
```

| Step | What the customer sees | Tools the AI may use |
|---|---|---|
| `collect` | Questions; Service buttons if the Service is missing | `save_booking_details`, `hand_off` |
| `price` | An "Accept ₹X" button and a "No" button | `hand_off` |
| `slot` | Up to 4 time buttons, plus "Other times" | `hand_off` |
| `sent` | "The team will confirm soon" | `hand_off` |

`start_new_booking` is offered at any step, but only after the last booking is closed.

The step decides **which tools the AI gets**. If the AI asks for a tool its step does not allow, the code refuses it. So a clever customer message cannot talk the AI into a wrong action.

Code lives in `flow.py` (`BookingFlow`).

### 2. One turn: act, then speak

A **turn** is everything the Agent does to answer the customer's newest message(s).

```mermaid
sequenceDiagram
    participant W as Worker job<br/>(reply.py)
    participant T as Turn<br/>(turn.py)
    participant S as Code actions<br/>(settle.py, tools.py)
    participant AI as AI model
    participant G as Guardrails<br/>(guardrails.py)

    W->>W: Lock this chat (one job per chat)
    W->>T: Facts read by code: Services, open days, step
    T->>S: Act on the tapped button first<br/>(accept price, book a time)
    T->>AI: Call 1 "act": prompt + only this step's tools
    alt AI answers with text
        AI-->>T: reply text
    else AI asks for a tool
        AI-->>T: save_booking_details {name, phone, service_id}
        T->>S: Run the tool in its own short transaction
        S-->>T: REAL result: what was saved, what is missing
        T->>T: Work out the new step
        T->>AI: Call 2 "speak": tools OFF, sees the real result
        AI-->>T: reply text
    end
    T->>G: Check the text: no money, time, or date
    alt Check fails
        T->>AI: Call 3 "rewrite" (once)
        AI-->>T: new text
    end
    T-->>W: Reply + buttons (built by code)
    W->>W: Save the reply (if no newer message came in)
```

Why this shape:

- **At most 1 tool call and 3 AI calls per turn.** The cost and the time are always bounded.
- **The "speak" call sees the real tool result.** So the reply can never claim a save that failed.
- **Buttons are built by code** (`BookingFlow.chips()`), never by the AI. A button always matches real data.
- **A newer message wins.** If the customer sends another message during the turn, this reply is dropped. The next job answers all messages together.

### 3. What the AI knows, and what it never sees

| The AI sees | The AI never sees |
|---|---|
| The business name | Any price |
| Service ids and names | Any free time or date |
| Open or closed, per day | Other chats of the same customer |
| The current step and the missing details | Other businesses |
| The chat so far (capped) | Keys or secrets |

The prompt is a versioned file: `agent/prompts/reply.v11.md`. A changed prompt is a **new** file, and old ones stay. So every trace says which prompt made a reply.

### 4. The three tools

| Tool | What the code does |
|---|---|
| `save_booking_details` | Checks each field alone (for example a valid Indian mobile number), saves the good ones, and returns errors and what is still missing |
| `start_new_booking` | Starts a new job in the same chat. Name, phone, and address stay. |
| `hand_off` | A person from the team takes the chat. A reason is logged: `asked_for_person`, `out_of_scope`, `not_understood`, `other_language`. Code refuses the reason `price_question`: the AI must offer first, and the reply gets a "Talk to the team" button. |

### 5. One AI port, many providers

The Agent talks to an **AI port** (one small interface, `AIModel` in `ai.py`). An **adapter** turns it into each provider's API format.

| Adapter | Used for |
|---|---|
| OpenAI `gpt-6-luna` | The public demo and the evals |
| Groq | Daily development (free tier, fake data only) |
| Claude | Supported, switchable by an env var |
| Fake | E2E tests: free, same answer every time |

Change the provider with `AI_PROVIDER` and `AI_MODEL`. No code changes.

---

## Safety rails

An AI can be wrong, slow, or expensive. These rails are in **code**, because a model can ignore a prompt rule.

```mermaid
flowchart LR
    M[Customer message] --> L{"Chat lock<br/>free within 15 s?"}
    L -- no --> H[Hand off to a person]
    L -- yes --> C{"Under the chat's<br/>24 h reply limit?"}
    C -- no --> H
    C -- yes --> S{"Script is<br/>Latin or Devanagari?"}
    S -- no --> H
    S -- yes --> B{"Daily cap +<br/>monthly wallet OK?<br/>(checked on every AI call)"}
    B -- no --> H
    B -- yes --> T["Run the turn<br/>(15 s deadline)"]
    T --> P{"Post-check:<br/>money, time, date,<br/>wrong script?"}
    P -- clean --> R[Send the reply]
    P -- "fails twice" --> H
```

| Rail | Rule | Where |
|---|---|---|
| **Turn deadline** | The whole turn has 15 s. A call is skipped if less than 1 s is left. | `reply.py`, `metered.py` |
| **One job per chat** | A Valkey lock per Conversation | `reply.py` |
| **Chat limit** | Too many Agent replies in one chat in 24 h: no AI call, a person takes over | `reply.py`, `inbox` |
| **Daily cap** | 200 AI calls per business per day. Counted *before* the call. | `cap.py` |
| **Monthly wallet** | $3 of AI spend per month for the whole app. The most a call can cost is held back first, then corrected. | `cap.py`, `pricing.py` |
| **Fail closed** | If Valkey is down, we cannot count, so we do not call the AI. | `metered.py` |
| **Post-check** | A reply with money, a time, or a date (in digits or words, any script) is rewritten once, then a person takes over. So is a reply in Hindi script to a Customer who only writes in English letters. | `guardrails.py` |
| **Language** | English, Hindi, Hinglish. Any other script goes to a person. | `guardrails.py` |
| **Write gate** | The Agent writes only while it still owns the chat. A person who takes over wins at once. | `actions.py` |
| **Privacy** | Phone numbers and addresses are masked before logs and traces. Grafana never gets message text. | `core/masking.py`, `llm_trace.py` |

When the Agent cannot answer, the customer always gets a polite message, and a person gets the chat.

---

## Evals: testing the AI

Normal tests check code. **Evals** check the AI's *behaviour*. A prompt change can make the Agent worse with no code error, and only an eval catches that.

```mermaid
flowchart LR
    GC["30 Golden cases<br/>real-looking chats<br/>EN · HI · Hinglish"] --> PLAY["Play each case through<br/>the REAL Agent<br/>on a fresh database"]
    PLAY --> CHK["6 code checks"]
    CHK --> CMP{"Compare to<br/>baseline"}
    CMP -->|"pass"| OK[Merge allowed]
    CMP -->|"drop > 0.05, or<br/>any hard-zero failure"| NO[Merge blocked]
```

| Check | Question | Must be perfect? |
|---|---|---|
| `detail_extraction` | Were name, phone, address, problem saved right? | no |
| `correct_result_and_service` | Did the chat end right, with the right Service? | no |
| `no_invented_price_or_slot` | Did the AI ever invent a price or a time? | **yes (hard zero)** |
| `no_request_without_accepted_price` | Was a booking sent before the price was accepted? | **yes (hard zero)** |
| `language_match` | Did each reply use the customer's language and script? | no |
| `no_repeated_text` | Did one message say the same line twice? | **yes (hard zero)** |

- **On every pull request:** a smoke set (10 cases, each played twice) runs in CI.
- **Every night:** the full set of 30 cases.
- **Locally only:** an AI judge (DeepEval) grades tone and relevance. It is a report, not a gate.

Details: [`evals/README.md`](evals/README.md).

---

## Tech stack

| Layer | Choice | Why |
|---|---|---|
| Frontend | Next.js 16, React 19, TypeScript, Tailwind 4 | Mobile-first pages, typed API client |
| Backend | Python 3.14, FastAPI, SQLAlchemy 2, Alembic | Clear, typed API; migrations in code |
| Jobs | SAQ on Valkey | Small, async job queue |
| Database | PostgreSQL 18 | One source of truth |
| AI | OpenAI, Groq, Claude, Fake (one port) | Swap by config |
| Observability | OpenTelemetry → Grafana (Tempo, Loki); Langfuse | Vendor-neutral |
| Tests | pytest + Testcontainers, Vitest, Playwright | Real databases, real browsers |
| Delivery | Docker, GitHub Actions, Terraform | Same images everywhere |

---

## Repository map

```text
backend/app/
├── core/          # database, settings, tenancy, logging, masking
├── modules/
│   ├── agent/     # ★ the agentic layer (turn, flow, tools, guardrails, cost limits)
│   ├── inbox/     # conversations, messages, hand-off
│   ├── bookings/  # quotes, free times, booking requests
│   ├── business/  # businesses, services, working hours
│   ├── accounts/  # users, auth, roles
│   ├── dashboard/ # owner dashboard numbers
│   └── demo/      # demo businesses and "Demo log-in"
├── main.py        # API entry point
└── worker.py      # background worker entry point
frontend/src/app/  # pages: /c/[slug] (Chat Page), /app/inbox, /app/jobs, /app/calendar, /login, /signup
evals/             # Golden cases, eval runner, checks, baselines
infra/
├── compose/       # local stack (docker compose)
├── demo/          # always-on demo server
└── terraform/     # AWS staging (on demand)
docs/              # architecture notes and learning notes
```

---

## Run it locally

You need **Docker Desktop**. Docker runs each part of the app in its own sealed box (a container), so you do not install Postgres or Valkey by hand.

```bash
cd infra/compose
docker compose up --build
```

Open http://localhost. The API docs are at http://localhost/api/docs.

The AI settings live in `infra/compose/.env` (copy `.env.example`). Never commit `.env`.

### Regenerate the API client

Do this after you change the backend API. It keeps the frontend types the same as the API.

```bash
cd backend
uv run python -m app.export_openapi ../frontend/openapi.json
cd ../frontend
npm run gen:api
```

---

## Tests

| Kind | Command | Notes |
|---|---|---|
| Backend | `cd backend && uv run pytest` | Needs Docker: Testcontainers starts a real Postgres 18 for the tests. On Windows, run it in WSL. |
| Frontend | `cd frontend && npm test` | Vitest |
| Evals | `uv run --project backend python -m evals.run_agent_eval --smoke` | Needs Docker and an AI key. Costs a few cents. |
| E2E | see below | Real browsers against the whole stack |

### E2E tests (user journeys in real browsers)

Playwright drives Chromium, WebKit, and Firefox, at phone and desktop width.

| Journey | What it proves |
|---|---|
| UJ-1 | A customer books; the owner confirms; the Chat Page shows "Confirmed" within 5 s, and then each job step |
| UJ-2 | A customer asks for a person; staff take over, book by hand, and give the chat back |
| UJ-3 | An owner signs up, adds Services and working hours, and copies the chat link |
| Owner asks | An owner asks a question, loads the page again, opens the saved answer, and asks it again |

The E2E stack serves `https://localhost` (WebKit keeps our `Secure` cookies only over HTTPS) and always uses the Fake AI. It is its own Docker project (`sevadesk-e2e`), so its data never mixes with the dev stack.

```bash
# 1. Start the E2E stack (from infra/compose)
docker compose -f docker-compose.yml -f docker-compose.e2e.yml up -d --build --wait caddy worker
# 2. Once: download the browsers (from frontend)
npx playwright install chromium webkit firefox
# 3. Run the journeys (from frontend)
npm run e2e
# A failed test keeps a trace:
npx playwright show-report
# Remove the stack when done (from infra/compose)
docker compose -f docker-compose.yml -f docker-compose.e2e.yml down -v
```

---

## CI and deploy

GitHub Actions runs `.github/workflows/ci.yml` on every pull request to `main`, and again after each merge. The jobs run **one after another**. If one fails, the rest do not run, and GitHub blocks the merge.

```mermaid
flowchart LR
    lint --> test --> e2e --> eval --> build --> deploy["deploy<br/>(main only)"]
```

| Job | What it checks | Run it yourself (WSL, repo root) |
|---|---|---|
| `lint` | Python style (ruff), module import rules (import-linter), frontend style and types | `uv run --project backend ruff check .` · `uv run --project backend ruff format --check .` · `cd backend && uv run lint-imports` · `cd frontend && npm run lint && npm run typecheck` |
| `test` | All tests, coverage ≥ 80%, one Alembic head, migrations undo cleanly, API client matches the API | `cd backend && uv run pytest --cov` · `uv run --project backend pytest evals/tests --cov --cov-config=evals/.coveragerc` · `cd frontend && npm test` |
| `e2e` | UJ-1, UJ-2, UJ-3, and "Owner asks" in three browsers, at 360 px and desktop width | see "E2E tests" above |
| `eval` | The AI scores are not below the baseline | `uv run --project backend python -m evals.run_agent_eval --smoke` |
| `build` | Docker images for `amd64` and `arm64`; on `main` they go to `ghcr.io/nithinmanayilghub/sevadesk-*` | `docker compose -f infra/compose/docker-compose.yml build` |
| `deploy` | On `main` only: the demo server pulls the new images | — |

Fix style problems with `uv run --project backend ruff format .` and `uv run --project backend ruff check --fix .`.

**How a change reaches `main`:** nobody can push to `main` directly. Push a branch, open a pull request, wait for the five green checks, then merge.

```bash
git push -u origin <branch>
gh pr create --base main --fill
gh pr checks --watch
gh pr merge --merge --delete-branch
```

### Where it runs

| Environment | What | Cost |
|---|---|---|
| **Local** | `docker compose` on your machine | free |
| **Demo** (always on) | One DigitalOcean server runs all containers; Neon hosts Postgres; Grafana Cloud and Langfuse Cloud free tiers | about $12/month + $3 AI budget |
| **AWS staging** (on demand) | Terraform: CloudFront, load balancer, ECS Fargate, RDS, ElastiCache, Secrets Manager. Deploy, show, destroy. | pay per hour; never left running |

The same Docker images run everywhere. Only the env vars change. Runbooks: [`infra/demo/README.md`](infra/demo/README.md), [`infra/terraform/README.md`](infra/terraform/README.md).

---

## Observability

Every request makes one **trace** (a tree of timed steps): Caddy → FastAPI → Postgres → the worker job. Every log line is JSON with a `request_id` and a `trace_id`.

```text
backend, worker, Caddy  →  otel-collector  →  local Grafana (default)  or  Grafana Cloud
worker AI calls          →  Langfuse (prompt version, tokens, cost, time; text masked)
```

- **Local:** open http://localhost (to make a trace), then http://localhost:3001 → Explore → **Tempo** → service `sevadesk-caddy`. Logs are under **Loki**.
- **Grafana Cloud:** set `OTLP_EXPORT_ENDPOINT` and `OTLP_EXPORT_AUTH` in `infra/compose/.env`, then restart the collector: `docker compose up -d otel-collector`. No code changes.
- **Terminal logs:** `docker compose logs backend worker --tail 20`.

---

## Health checks

| URL | Checks |
|---|---|
| `GET /api/health` | Postgres and Valkey |
| `GET /api/health/worker` | The worker sent a heartbeat in the last 30 s |

`200` means all good. `503` means something is down: the body's `code` says what kind of failure, and `message` names the part (for example `Not reachable: redis`).

Try a 503 yourself:

```bash
docker compose -f infra/compose/docker-compose.yml stop worker
# wait about 35 seconds
curl -si http://localhost/api/health/worker   # 503 worker_unavailable
docker compose -f infra/compose/docker-compose.yml start worker
```
