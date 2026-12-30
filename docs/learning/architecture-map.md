# SevaDesk architecture map (end of Epic 9, after Story 9.3)

Epic 1 built the **skeleton**: every part exists and talks to the others, but the app only says
"Namaste". Epics 2+ put real features into this skeleton.

## 1. One request, end to end (runtime)

```mermaid
flowchart LR
    U([Browser]) -->|HTTPS| C[Caddy<br/>front door + TLS]
    C -->|"/"| F[Frontend<br/>Next.js]
    C -->|"/api/*"| B[Backend<br/>FastAPI]
    B -->|SQL| P[(Postgres<br/>data)]
    B -->|"put job"| V[(Valkey<br/>job queue + heartbeat)]
    V -->|"take job"| W[Worker<br/>SAQ]
    W -->|SQL| P
    W -->|"heartbeat key (30 s TTL)"| V

    C -. spans .-> O[OTel collector]
    B -. "spans + JSON logs" .-> O
    W -. spans .-> O
    O -. "one trace" .-> G[Grafana<br/>local lgtm or Grafana Cloud]
```

- The **job** carries a `traceparent` label, so the worker's work joins the same trace as the request.
- `/api/health` asks Postgres, Valkey, and the worker heartbeat key. If one is missing, it answers 503.

## 2. Where the same app runs

| Place | How it starts | Postgres | TLS | Cost |
|---|---|---|---|---|
| Laptop | `docker compose up` (infra/compose) | container | Caddy, local | $0 |
| Demo (DigitalOcean droplet) | CI after every merge to main (infra/demo) | Neon (cloud) | Caddy + sslip.io | $12/month |
| AWS staging (interview) | `deploy.sh` / approved workflow (infra/terraform) | RDS | CloudFront (`*.cloudfront.net`) | cents per hour, then `destroy.sh` |

On AWS the parts change names but keep their jobs: **CloudFront + ALB** = Caddy (CloudFront adds HTTPS,
the ALB routes `/api/*`), **ECS Fargate** = the three containers, **RDS** = Postgres, **ElastiCache** =
Valkey, **Secrets Manager** holds `DATABASE_URL` (and the OpenAI key in interview mode).

## 3. How code reaches the world (delivery)

```mermaid
flowchart LR
    D[You: story branch] -->|PR| CI{CI<br/>lint, test, eval, build}
    CI -->|green + merge| M[main]
    M -->|images tagged with commit SHA| R[(GHCR)]
    R -->|"deploy job: SSH, pull, migrate, start"| DEMO[Demo droplet]
    DEMO -->|"/api/v1/hello version == SHA?"| OK([proved live])

    M -. "Run workflow + your approval" .-> AWS[aws-staging workflow]
    AWS -->|"OIDC: short login, no keys"| ROLE[sevadesk-deployer role<br/>inside the boundary]
    ROLE -->|Terraform| STG[AWS staging]
    STG -->|"destroy → check-clean"| CLEAN([nothing billable left])
```

## 4. Safety rails built in Epic 1

| Rail | Stops what |
|---|---|
| Branch protection + CI | broken code reaching main |
| Eval harness (exit 0/1/2) | the agent's answers getting worse without anyone noticing |
| Version check after deploy | "deployed" when the old code still runs |
| PII masking in logs | phone numbers and similar data in logs |
| OIDC + approval + boundary | stolen keys; unapproved AWS changes; a role that grows into an admin |
| `check-clean.sh` + $5 budget | a forgotten AWS bill |

## 5. Epic 2: who is calling, which Business, what may they do

Epic 2 put **people** into the skeleton: sign-up, log-in, one Business per User, Roles, a team, and a theme.
Every `/api/*` request that needs a User goes through the same gates, in this order:

```mermaid
flowchart LR
    U([Browser]) -->|"cookie: session token"| R[Route with ActorDep]
    R --> S{resolve_session<br/>hash token, find session,<br/>idle? membership active?}
    S -->|no| E401[401 → /login]
    S -->|yes| A[Actor<br/>user_id, business_id, roles]
    A --> T[tenant_scope business_id<br/>repositories filter by Business]
    T --> P{require_roles<br/>FR-10 table}
    P -->|no| E403[403]
    P -->|yes| DB[(Postgres<br/>only this Business's rows)]
    A -.->|"GET /me: roles, permissions, theme"| FE[Frontend /app layout<br/>hides pages + sets data-theme]
```

| Gate | Lives in | Stops what |
|---|---|---|
| Session cookie (only a hash stored) | `accounts/service.py` `resolve_session` | strangers; a leaked database giving working logins |
| Tenant scope | `core/tenancy.py`, `core/repository.py` | Owner A reading Business B's data (answers 404) |
| Roles | `accounts/permissions.py` `require_roles` | a Technician doing an Owner action (403) |
| Frontend route registry | `frontend/src/lib/pages.ts` | which /app pages exist, who may open them, the nav tabs, the settings links and the landing page; a page with no row is blocked (display only; the backend still checks) |

Per-person data (email, password hash, theme) sits on the global `users` table. Business data
(memberships, invites, and everything later) sits on tenant tables with a `business_id`.

## 6. Epic 3: the Owner sets up, the Customer gets a link

Epic 3 gave each Business something to sell, and a public door for Customers. The Owner adds
**Services** (with Prices) and **Working Hours** (plus closed days). When both exist, the Business
is "taking requests", and the Owner shares the **chat link** `/c/{chat_slug}`.

```mermaid
flowchart LR
    subgraph Owner["Owner (logged in, ActorDep)"]
        S[Settings → Services<br/>/api/v1/services] --> DB
        H[Settings → Working Hours<br/>/api/v1/working-hours, closed-days] --> DB
        K[Dashboard checklist<br/>GET /api/v1/setup] -->|"Copy chat link"| L(["/c/cafe-ravi-94j2w5"])
    end
    L -->|"shared on WhatsApp"| CU([Customer's phone<br/>no login])
    CU --> CP[Chat Page<br/>GET /api/v1/chat/slug]
    CP --> SH{slug shape OK?}
    SH -->|no| N404[404 Chat page not found]
    SH -->|yes| FB[find_by_chat_slug]
    FB -->|none| N404
    FB -->|Business| TS[tenant_scope from the SLUG<br/>not from a cookie]
    TS --> DB[(Postgres<br/>businesses, services,<br/>working_hours, closed_days)]
    DB --> OUT["name, taking_requests,<br/>active Services (no ids)"]
```

| Part | Lives in | What it guarantees |
|---|---|---|
| `businesses.chat_slug` (UNIQUE, never changes) | `business/models.py`, migration 0008 | a shared link keeps working and names one Business |
| Tenant from the slug (AD-3 b) | `business/service.py` `get_chat_page` | the public page shows only the Business the link names, whoever is logged in |
| Slug shape check before the database | `_SLUG_SHAPE` | odd links give 404, never 500 |
| Active Services only, no ids | `list_active()`, `ChatServiceOut` | Customers see only what is really for sale, and no internal ids |
| `hours_on(session, day)` | `business/service.py` | the front door Epic 5 uses for booking slots |
| Chat Page size budget (≤ 200 KB gzip) | `frontend/scripts/chat-page-size.mjs`, CI | the page stays fast on cheap phones (198.7 KB after Story 4.1: little room left) |
| Landing page size budget (≤ 1 MB, photos at phone width, WebP) | same script, `PAGES` list (Story 8.3) | the Chat Page was 204.7 KB of 204.8 KB in Story 8.3: landing motion lives in `landing/landing.css` (landing route only), and Tailwind skips test files (`@source not`) so their words add no classes |
| `GET /api/v1/demo` → `{enabled, chat_slug}` | `demo/router.py` (Story 8.3) | off sites answer from the setting alone; on demo sites one audited global lookup (`system_scope("demo_status")`), then the slug is read inside the demo Business's own tenant |

Two ways a tenant is chosen now: a **session cookie** (Owner and team, section 5) or a **chat slug**
(Customers, this section). Epic 4 adds the third: a **job payload** for the worker.

## 7. Epic 4: the Customer writes (Story 4.1)

A new module, **inbox**, owns 4 tenant tables: `customers`, `visitor_tokens`, `conversations`,
`messages`. A Customer has no login. Their browser gets a random **visitor cookie**; inbox stores
only a hash of it (mixed with the Business id, so one browser cannot be linked across Businesses).

```mermaid
flowchart LR
    CU([Customer's browser<br/>visitor cookie]) -->|"POST /api/v1/chat/slug/messages<br/>body + client_message_id"| R[inbox router]
    R --> D[ChatBusinessDep<br/>slug → Business → tenant_scope]
    D --> IP{IP limit<br/>per Business}
    IP -->|over| E429[429]
    IP --> W[WebchatChannel<br/>cookie → hash → visitor row LOCK<br/>→ Conversation LOCK]
    W --> S[inbox.service.receive_message]
    S --> DUP{same client_message_id<br/>already saved?}
    DUP -->|yes| SAME[return it, no copy]
    DUP -->|no| CL{Conversation limit}
    CL -->|over| E429
    CL --> SEQ[seq = last_seq + 1<br/>save Message]
    SEQ --> DB[(Postgres)]
```

| Part | Lives in | What it guarantees |
|---|---|---|
| `ChatBusinessDep` | `business/dependencies.py` | every public chat route runs inside the slug's Business; none can forget the scope |
| Channel port + webchat adapter | `inbox/channel.py`, `inbox/webchat.py` | the save logic never sees a cookie; WhatsApp later = a new adapter |
| Two locks, fixed order (visitor row, then Conversation) | `inbox/webchat.py`, `inbox/repository.py` | a double tap makes one chat; two writers never get the same `seq`; no deadlock |
| `client_message_id` (UNIQUE per Conversation) | `inbox/service.py`, `messages` table | a retry never saves a copy |
| GET writes nothing | `inbox/router.py` | the cookie is set on the first visit; the database row comes with the first send (AD-5) |
| No `conversation_id` in public routes | `inbox/schemas.py`, test | a visitor cannot ask for someone else's chat |

Tenant sources now: **session cookie** (team), **chat slug** (Customers). Epic 6 adds the **job payload**.

## 8. Epic 4: the Chat Page stays live (Story 4.2)

The page asks "anything new?" every 5 s (a **poll**). Most answers are "no", so that answer
must be cheap: it comes from Redis only, and Postgres is not touched.

```mermaid
flowchart LR
    CU([Chat Page<br/>cookie + cursor]) -->|"GET .../messages?cursor=v1.biz.seq.ver"| R[inbox router → poll]
    R --> M{Redis map<br/>chat_visitor:biz:hash<br/>slug matches?}
    M -->|yes| L1[count poll<br/>per IP]
    L1 --> V{Redis ver:biz:conv<br/>= cursor version?}
    V -->|yes| NC["changed: false<br/>(no Postgres)"]
    M -->|no| SLOW
    V -->|no| SLOW[slow path: slug → Business<br/>count poll, read ver FIRST,<br/>then Messages after seq]
    SLOW --> DB[(Postgres)]
    SLOW --> MAP[write the map again]
    SLOW --> NEW["changed: true<br/>new Messages + snapshot + cursor"]
    SEND[POST a Message] -->|after commit| BUMP[INCR ver:biz:conv]
```

| Part | Lives in | What it guarantees |
|---|---|---|
| `ver:<business_id>:<conversation_id>` (version counter) | `core/versions.py` | goes up only **after** a commit; starts at a random big number, so a lost key never matches an old cursor |
| Fast and slow paths in one module (`poll_chat`, `poll_for_member`) | `inbox/poll.py` | the router only passes the cookie token, cursor and IP; every poll rule (count once, cursor rule, Redis down = 503) lives in one place |
| `chat_visitor:<business_id>:<token_hash>` (the map) | `inbox/webchat.py` | written only by the slug's own slow poll, so a hit proves the Business and the Conversation |
| Order rule: version first, then Messages | `inbox/poll.py` `poll_conversation` | a send that commits between the two reads is never missed: the next poll reads again |
| Cursor `v1.<business>.<after_seq>.<version>` | `inbox/schemas.py` | the browser never reads inside it; a cursor we did not make = a full poll |
| Poll limit 600 / 60 s per IP per Business | `inbox/poll.py` | counted only after the map proves the Business, so a forged id makes no Redis key |
| `usePoll` | `frontend/src/api/usePoll.ts` | one loop for every live screen: 5 s, never two at once, abort at 5 s, stops when hidden |
| `chatItems` | `frontend/src/lib/chatPoll.ts` | one list sorted by `seq`: a reply shows below the Customer's own send |

Tenant sources now: **session cookie** (team), **chat slug** (Customers), and on the fast poll
the **visitor token**, proven by the map. Epic 6 adds the **job payload**.

## 9. Epic 4: the team sees every chat (Story 4.3)

```mermaid
flowchart LR
    B[Inbox tab, every 5 s] --> A[ActorDep: session → member + Business]
    A --> L[count_inbox_poll<br/>120 / 60 s per member]
    L --> R[require_roles<br/>Owner or Staff]
    R --> Q["ONE query: conversations JOIN newest message<br/>(seq = last_seq)<br/>ORDER BY pinned, last_message_at, id (all DESC)"]
    Q --> IX[(ix_conversations_inbox_order)]
    Q --> P["InboxPage: rows + next_cursor<br/>+ chat_slug + timezone"]
    SHELL["/app layout, every 5 s"] --> C[needs-human-count] --> IX
    SEND[Customer sends] --> T["last_message_at = max(old, new)"]
```

| Part | Lives in | What it guarantees |
|---|---|---|
| `conversations.last_message_at` (a denormalized column) | `inbox/models.py`, migration `0010` | the sort never scans Messages; `max()` keeps it from going back when an earlier-started send saves later |
| `PINNED` = `state = 'handoff'` as fixed SQL text | `inbox/models.py` | the same expression in the index and every query, so Postgres can use the index even for a prepared query |
| `ix_conversations_inbox_order` | `inbox/models.py`, migration `0010` | one index serves the list order, the next page, and the count |
| Keyset cursor `v1.<pinned>.<microseconds>.<id>` | `inbox/schemas.py` `InboxCursor` | a new Message cannot make a row show twice or go missing between pages; the id breaks ties |
| `limit + 1` | `inbox/repository.py` `inbox_page` | one query also says "there is a next page" |
| Poll limit 120 / 60 s per member, both routes | `inbox/service.py` `count_inbox_poll` | a lockout lasts at most a minute; Redis down = 503 (fail closed) |
| `appendPage` / `mergePoll` | `frontend/src/lib/inboxList.ts` | Load more never shows a row twice; a poll never shrinks a long list |
| No poll during Load more + `signal.aborted` check | `frontend/src/components/InboxList.tsx` | an older poll answer never wipes a page that was just added |
| `useNeedsHumanCount` | `frontend/src/lib/useNeedsHumanCount.ts` | the red number on every app page; never asked for by a Technician-only User |

## 10. Epic 4 complete: reply, Handoff, and delete (Stories 4.4–4.5)

```mermaid
flowchart LR
    subgraph Customer
        CP[Chat Page<br/>polls every 5 s]
    end
    subgraph Team["Owner / Staff (logged in)"]
        IN[Inbox list] --> CV[ConversationView<br/>polls every 5 s]
        CV --> HB[Handoff bar:<br/>Take over / Give back]
        CV --> RP[Reply]
        CV --> CS["Customer sheet<br/>(Owner only)"]
    end
    CP -->|POST send| WS["webchat.open_conversation<br/>lock 1: token → lock 2: Conversation"]
    RP -->|POST reply| SV
    HB -->|take-over / give-back| SV
    CS -->|DELETE customer| DEL["delete_customer → bookings.delete_for_customer<br/>Role check → capacity lock → delete Bookings<br/>then callback: lock Customer → tokens → Conversations<br/>delete Messages → Conversations → tokens → Customer"]
    WS --> SV["inbox/service.py<br/>_append, start_handoff, end_handoff"]
    SV --> PG[(Postgres)]
    DEL --> PG
    SV -->|after commit| RV[("Redis ver:<br/>version + 1")]
    DEL -->|after commit| RV
    RV -.->|"version differs → slow path"| CP
    RV -.-> CV
```

| Part | Lives in | What it guarantees |
|---|---|---|
| `start_handoff` / `end_handoff` (the only state setters) | `inbox/service.py` | one place decides who replies; a code guard test refuses state writes anywhere else |
| `_append` | `inbox/service.py` | a Customer send and a team reply number, sort and announce a Message the same way |
| `delete_customer` | `inbox/service.py` | all of a Customer's rows go in one transaction, child-first; never a half delete (NFR-8) |
| One lock order: token → Conversation | `webchat.py`, `service.py` | a send and a delete only queue, never deadlock; a test fails if the order changes |
| `ensure_and_lock` | `inbox/repository.py` | a send that waited for a row a delete removed makes it again: a new Customer, not a 500 |
| `delete_where` | `core/repository.py` | every DELETE gets the Business filter from one place |
| `manage_customer_data` (Owner only) | `accounts/permissions.py` | Staff and Technicians get 403 before any lookup, for real and fake ids alike |
| Version bump after commit | `core/versions.py` | every change (reply, Handoff, delete) wakes open screens on their next poll |

Epic 4 in one line: a Customer chats without an account, the team sees and answers every chat
live within 5 s, a person can take over from the Agent, and the Owner can erase a Customer.
Since the refactor of 29 Nov 2026, `bookings.delete_for_customer` owns the lock order, like `book_for_customer`: Role check, capacity lock, delete the Bookings, then inbox's callback deletes its own rows. A Booking change on a chat also bumps that chat's version (AD-7).

## 11. Epic 5 complete: Slots, Bookings, Calendar, and delete (Stories 5.1–5.5)

```mermaid
flowchart LR
    subgraph Team["Owner / Staff (logged in)"]
        SL[Free Slots list] -->|GET /bookings/slots| FS
        PH[Phone-in form] -->|POST /inbox/phone-bookings| BK
        CB[Book from a chat] -->|POST /inbox/conversations/id/bookings| BK
        CAL[Calendar day / week] -->|GET /calendar| LC
        BS[Booking sheet] -->|POST /bookings/id/cancel or complete| MS
        CS["Customer sheet<br/>(Owner only)"] -->|GET .../customer| CD
        CS -->|DELETE /inbox/customers/id| DEL
    end
    subgraph Bookings["bookings module (owns the bookings table)"]
        FS["_free_slots<br/>Working Hours − closed days − live Bookings (is_live)"]
        BK["book_for_customer<br/>Role check → capacity lock → find/make Customer (callback) → recount → save"]
        MS["move_state (guarded UPDATE)<br/>confirmed → cancelled / completed"]
        LC["list_calendar<br/>Role → own-jobs filter → window → rows → names (callback)"]
        CNT["count_for_customer<br/>every state"]
        DFC["delete_for_customer<br/>Role check → capacity lock → delete Bookings → inbox callback"]
    end
    CD["inbox.customer_details<br/>Role check first"] --> CNT
    DEL["inbox.delete_customer"] --> DFC
    FS --> PG[(Postgres)]
    BK --> PG
    MS --> PG
    LC --> PG
    CNT --> PG
    DFC --> PG
```

| Part | Lives in | What it guarantees |
|---|---|---|
| `is_live`, `status_of`, `MOVES` | `bookings/status.py` | ONE file for the Booking rules: what holds a Slot (SQL form, for counts), the effective state and allowed actions (Python form, for screens; a test proves both forms agree), and which action moves which state with which Permission. Screens show the `actions` the server sends. |
| `BusinessClock`, `open_hours` | `business/schemas.py`, `business/service.py` | ONE clock (`business_service._now`) for Business time: today, local midnight, the timezone. A week of hours costs 2 queries. |
| `_free_slots` | `bookings/service.py`, `slots.py` | the Slot list and the recount under the lock use the same math |
| Capacity lock (`pg_advisory_xact_lock`) | `bookings/repository.py` | two bookings for the same Business queue; the second recounts and sees the first |
| `_capacity_writer` | `bookings/service.py` | every write does Role check → lock in that order (AD-15); a guard test refuses any other caller of the lock |
| Callbacks (`find_or_make_customer`, `describe_customers`, `delete_own_rows`) | inbox → bookings | bookings never imports inbox, yet runs inbox's step at the right moment (after the lock, after the filter) |
| `move_state` | `bookings/repository.py` | check and write in one UPDATE; two clicks at once → one wins, the other gets 409 |
| Own-jobs filter | `accounts` → `list_calendar` | a Technician sees only their jobs, and never another job's Customer phone |
| `count_for_customer` + `delete_for_customer` | `bookings/service.py` | the confirm names every Booking the delete removes; Bookings go before the Customer row (child first) |

Epic 5 in one line: the team sees real free Slots, books a job from a chat or a phone call
without double-booking, cancels or completes it, sees the day or week on a Calendar, and a
Customer delete now erases their Bookings too.

## 12. Epic 6 complete: the AI Agent books, Staff decide, requests expire (Stories 6.1–6.11)

```mermaid
flowchart LR
    subgraph Customer["Customer (Chat Page, no account)"]
        MSG[Send a Message] -->|POST /chat/slug/messages| SAVE
        POLL["Poll every few s<br/>(Redis version first)"] --> SNAP
        FLIP["useExpiryFlip<br/>timer + visibilitychange"] -.->|12 h passed| COPY["'Not confirmed…' copy"]
    end
    subgraph Worker["SAQ worker (job payload = tenant)"]
        TURN["agent turn<br/>budget check → AI call (traced, capped) → tools → post-check"]
        CRON["cron :17 every hour<br/>due_businesses (system scope)"] -->|one job per Business| EXP["expire_business<br/>guarded UPDATE requested → expired"]
    end
    subgraph Team["Owner / Staff (Inbox)"]
        CARD["Booking Request card<br/>Confirm / Change / Decline"] --> SETTLE
        BADGE["Inbox badge<br/>Requested / Expired"]
    end
    SAVE["inbox: save Message"] -->|enqueue| TURN
    TURN -->|quote, free Slots, create request| REQ["bookings: create_request<br/>capacity lock → recount → save (12 h expiry)"]
    TURN -->|cannot help| HO[Handoff to a person]
    TURN -->|"read history and details, save reply"| AC["inbox.agent_chat<br/>the Agent front door<br/>write gate: does the Agent still have the chat?"]
    AC --> PG
    SETTLE["bookings._settle<br/>Role → capacity lock → guarded UPDATE"] --> PG[(Postgres)]
    REQ --> PG
    EXP --> PG
    EXP -->|after commit| VER[(Redis chat version)]
    SETTLE --> VER
    SNAP["poll snapshot<br/>booking_state + booking_expires_at"] --> VER
    BADGE --> PG
```

| Part | Lives in | What it guarantees |
|---|---|---|
| Background Agent turn | `agent/`, `worker.py` | the Customer's Message saves at once; the AI answers from a job, never inside the request |
| Safe fallback + Handoff | `agent/` | a failed or unsafe AI answer never reaches the Customer; a person takes over |
| Agent's front door into inbox (refactor 2026-12-16) | `inbox/agent_chat.py` | the Agent reads and writes a chat only here, and only while it still has the chat (FR-21); one read, `booking_details()`, gives the chosen Service and the missing details; an import rule forbids agent → `inbox/service.py` |
| Trace + cost cap + monthly budget | `agent/`, `core/` | every AI call is traced; one turn and one month have hard limits |
| Act, then speak | `agent/flow.py` | the AI's tools change data first; the reply only describes what really happened |
| `create_request` | `bookings/service.py` | a request holds its Slot under the same capacity lock as a Staff booking |
| `_settle` (Confirm / Change / Decline) | `bookings/service.py` | one frame: Role → lock → guarded UPDATE; two Staff at once → one wins, one gets 409 |
| `is_live`, `is_expired`, `status_of` | `bookings/status.py` | "expired" is true on read from second one; SQL and Python forms agree (tested) |
| Expiry sweep | `bookings/expiry.py`, `worker.py` | hourly, one cross-tenant read, one job per Business; it only writes down what reads already see |
| `useExpiryFlip` | `frontend/src/lib/bookingState.ts` | the Chat Page flips at 12 h even when the poll says "no change" |

Epic 6 in one line: the AI Agent answers every chat in the background, quotes prices, offers free
Slots and makes a Booking Request without inventing facts; Staff confirm, change or decline it;
and a request no one answers expires after 12 hours, safely, for every Business.

## 13. Epic 7 complete: evals guard the AI Agent (Stories 7.1–7.4)

```mermaid
flowchart LR
    subgraph Data["Golden Dataset (evals/datasets/)"]
        CARD[Scenario Card] -->|draft: AI writes chat| DRAFT[Draft case]
        DRAFT -->|review: a person approves| GOLD[30 reviewed Golden cases]
        GOLD -->|10 ids| SMOKE[smoke.json]
    end
    subgraph World["Eval world (Testcontainers)"]
        PG[(Postgres + seeded eval Businesses)]
        VK[(Valkey)]
    end
    subgraph Run["runner.py"]
        PLAY["play_case<br/>receive_message → reply.answer (real Agent loop)"] --> TR[Transcript from the DB]
        TR --> CHK["5 code checks<br/>2 hard zero"]
        CHK --> CMP["compare to baseline<br/>hard zero: 1.00 every run<br/>others: drop ≤ 0.05<br/>error: played once more<br/>provider down: 3 more plays (waits), then exit 3"]
    end
    GOLD -->|nightly / on demand: eval-full.yml| PLAY
    SMOKE -->|every same-repo PR: ci.yml, x2| PLAY
    PLAY --> PG
    PLAY --> VK
    PLAY -->|AI port| AI[OpenAI gpt-6-luna]
    CMP -->|PASS / FAIL| GATE{Merge gate}
    CMP -->|"every case chat, pass or fail"| ART["CI artifact<br/>eval-smoke-result (14 days)"]
    subgraph Local["Local only: pytest -m eval"]
        J["DeepEval metrics<br/>tone, relevancy, role, memory"] --> AJ[AdapterJudge]
        AJ --> MA["MeteredAI + BudgetMeter<br/>stop at $0.50"]
    end
    TR -->|code checks passed + Agent replied| J
    MA -->|AI port| AI
```

| Part | Lives in | What it guarantees |
|---|---|---|
| Golden case format + review | `evals/golden.py`, `golden_tool.py` | a case is used only after a person approved it; Service and Price always match the seed data |
| Eval world | `evals/eval_world.py` | a fresh real database and Valkey for each run; no Langfuse keys |
| Play | `evals/play.py` | each case runs the same Agent code production runs, not a copy |
| 5 code checks | `evals/golden_checks.py` | an invented Price or Slot, or a request without an accepted Price, is a hard zero |
| Baselines | `golden_baseline.json`, `golden_smoke_baseline.json` | each names its case set and version; a hard-zero failure can never be saved |
| Merge gate | `.github/workflows/ci.yml`, `evals/scoring.py` | a same-repo PR that makes the Agent worse cannot merge: a hard-zero failure, a drop of more than 0.05, or an `error` that repeats when the case is played once more (a provider outage gets 3 more plays, then exit 3: rerun); the key reaches only one step |
| Failed-case chats | `evals/runner.py`, CI artifact `eval-smoke-result` (`eval-full-result` nightly) | every case's real chat is kept 14 days, pass or fail, so a red gate can be read line by line |
| Nightly full set | `.github/workflows/eval-full.yml` | all 30 cases run every night or on demand |
| Local judge + budget | `evals/judge.py`, `evals/budget.py` | tone and other soft qualities are graded through our own AI port, and the run stops at the budget |

Epic 7 in one line: a person-approved set of real conversations replays through the real Agent,
code checks score each one against a saved baseline, CI blocks a PR that makes the Agent worse,
and a local AI judge grades tone within a fixed budget.

## 14. Epic 8 complete: a portfolio you can show (Stories 8.1–8.5)

```mermaid
flowchart LR
    V([Visitor]) -->|landing page| L[Landing page<br/>Story 8.3]
    L -->|demo Chat Page link| CP[Chat Page]
    L -->|Demo log-in| APP[App: Dashboard 8.1, Inbox, Calendar]
    SEED["demo reset<br/>Story 8.2"] -->|fresh demo Businesses| DB[(Postgres)]
    CP --> DB
    APP --> DB

    subgraph AWS["AWS interview run (Story 8.5)"]
        CF[CloudFront<br/>HTTPS, no cache] -->|"HTTP, CloudFront IPs only"| ALB[ALB]
        ALB -->|"/api/*"| BE[Backend]
        ALB -->|else| FE[Frontend]
        TASK["one-off ECS task<br/>demo reset"] --> RDS[(RDS)]
        BE --> RDS
        WK["Worker<br/>fake or OpenAI"] --> RDS
    end

    E2E["Playwright E2E<br/>Story 8.4: 3 journeys x 6 browsers"] -->|"E2E_BASE_URL"| CF
    E2E -->|"https://localhost"| LOCAL[Local E2E stack, FakeAI]
```

| Part | Lives in | What it guarantees |
|---|---|---|
| Dashboard | `frontend/src/components/Dashboard.tsx` | today at a glance for the Owner (8.1) |
| Demo seed + Demo log-in | `backend/app/modules/demo/` | fresh, fake demo Businesses; a no-password log-in only where `APP_ENV` is local, dev or demo (8.2) |
| Landing page | `frontend/src/app/page.tsx` | a small, fast page that links to the live demo (8.3) |
| E2E journeys | `frontend/e2e/` | UJ-1..3 in real browsers block a broken merge (8.4) |
| AWS interview run | `infra/terraform/` | HTTPS, demo mode, real Agent, then nothing billable left (8.5) |

Epic 8 in one line: a visitor lands on a fast page, tries the real product with fake data, the
journeys are tested in real browsers, and the whole app can stand up on AWS for one interview and
vanish again.

## 15. Epic 9 complete: the Technician's day (Stories 9.1–9.3)

```mermaid
flowchart LR
    T([Technician]) -->|"tap: On the way"| JP["Jobs page 9.1<br/>JobSteps 9.2"]
    O([Owner or Staff]) -->|Mark completed| CAL[Calendar / Dashboard]
    JP --> IN
    CAL --> IN

    subgraph TX["one request, one transaction, no worker"]
        IN["inbox.service<br/>save_job_step / complete_booking"] -->|"1. first"| BK["bookings<br/>lock, check, save the time"]
        IN -->|"2. only if it changed"| LINE["chat line<br/>is_notice = true"]
    end

    BK --> DB[(Postgres)]
    LINE --> DB
    DB -->|"poll, 5 s"| CP["Chat Page<br/>On the way: AC service."]
    DB -->|"poll, 5 s"| DASH["Dashboard<br/>truck or wrench pill"]
    CP --> C([Customer])

    C -->|asks a question| Q[(Valkey queue)]
    Q --> W["Worker: the AI reply"]
    DB -->|"neutral lines + Booking stage"| W
    W -->|"time check, then save"| DB
```

| Part | Lives in | What it guarantees |
|---|---|---|
| Jobs page | `frontend/src/components/JobsView.tsx` | a Technician sees only their own jobs (9.1) |
| Step rules | `backend/app/modules/bookings/status.py` | the server decides which buttons show (9.2) |
| Safe save | `bookings/service.py` `save_own_step` | the same tap twice is a success and changes nothing (9.2) |
| Chat line | `inbox/service.py` `_tell_progress` | step and line are saved together, or not at all (9.3) |
| Notice | `inbox/repository.py` `newest_seqs` | a progress line never ends a reply that we still owe (9.3) |
| What the AI knows | `agent/context.py`, `agent/flow.py`, `agent/guardrails.py` | the AI knows the job's stage, and code refuses a promised arrival time (9.3) |

Epic 9 in one line: the Technician taps a step, one transaction saves the step and the chat line, and
polls show it to the Customer and the team; the worker takes part only when the AI must answer.
