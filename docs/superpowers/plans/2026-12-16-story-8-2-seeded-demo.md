# Story 8.2 — Seeded demo Businesses with a reset command — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One command fills the demo with two ready Businesses (solo + team) and their chats and Bookings and puts them back on each run; a "Demo log-in" button logs a visitor in as the solo Owner.

**Architecture:** The `demo` module (top layer, AD-2) already seeds Businesses for evals (`seed_business`, Story 7.1). We add: (1) a "delete my rows" front door in each data module, (2) demo chats + Bookings built through the same front doors the Agent and the team use, (3) `reset_demo` = find demo Businesses by their seed Owner emails → delete their rows → seed again, all in ONE transaction, (4) a demo log-in route that starts a session for the solo Owner without a password, on local/dev/demo only. `deploy.sh` runs the reset after each deploy.

**Tech Stack:** FastAPI, SQLAlchemy 2, Postgres, pytest (integration tests in WSL), Next.js + vitest (Windows).

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 8.2: Seeded demo Businesses with a reset command". Issue #41.

## Global Constraints

- Seed and reset write ONLY through module front doors (`service.py`, `agent_chat.py`, `webchat.py`, `schemas.py`, `team.py`) — never another module's models or repositories (AR-2, import-linter `pyproject.toml:109-126` already allows these).
- Global lookups only inside `system_scope("seed")` (audited, AR-6). The demo log-in uses a NEW allow-listed caller `"demo_login"`.
- No real personal data: `example.com` emails, Customer names start with "Demo", phones from the fixed fake set `90000000NN` in `data.py`.
- No password in code: every seeded person gets `secrets.token_urlsafe(16)`, thrown away (like `evals/eval_world.py:87`). Nobody logs in to the demo by password.
- Real Businesses are never touched: deletes run only inside `tenant_scope(<demo business id>)`; `TenantRepository.delete_where` adds the tenant filter; global tables are deleted only by ids read from that Business's own rows.
- Seed and reset never commit; the CLI owns the one transaction (AD-15). A failed reset rolls back fully, so the old demo stays.
- No AI call during the seed: `receive_message` returns a `ReplyJob`; the seed drops it.
- Demo log-in works only when `app_env` is `local`, `dev` or `demo`; elsewhere → 404 `demo_off`, "The demo log-in is off on this site."

## Review Focus

1. Reset when NO demo exists yet (first deploy) → it only seeds, no error. (Task 3)
2. Reset when only ONE demo Business exists → it deletes that one and seeds both. (Task 3)
3. A real Business that exists during a reset → identical row counts after, in every tenant table + its users. (Tasks 1, 3)
4. Demo log-in on `app_env` staging or unset → 404, no session. (Task 4)
5. Seed late on Saturday (no free slot until Monday) → seed succeeds; Bookings land on Monday. (Task 2)

## Known limits (accepted for this story)

- The demo goes stale between deploys: the seeded Booking Request expires after 12 h (`REQUEST_TTL`), confirmed slots slide into the past, and a visitor (as Owner) can change Services or Hours for everyone. The next deploy resets it. A daily reset cron is a later choice.
- The chat slug changes on every reset, so Story 8.3 must link to Demo log-in, not a fixed `/c/<slug>`. The CLI prints the new slugs.
- The team Business has no visitor log-in (the spec asks only for the solo Owner).
- AWS (`APP_ENV=staging`) has no demo log-in yet, though FR-29 wants "demo logins" on AWS too. Story 8.5 (AWS) decides it: set `APP_ENV=demo` there or add a flag, and run the reset after the AWS deploy.
- Added after review: `GET /api/v1/demo` → `{enabled}`. One frontend image serves every site, so the login page asks at run time and shows "Demo log-in" only where it works.

## Learning tags

- CORE: `demo/reset.py`, each module's `delete_business_rows`, demo log-in (`demo/router.py`, `accounts/service.py`).
- STANDARD: `demo/chats.py`, `demo/data.py`, `LoginForm.tsx`, `deploy.sh`.
- BOILERPLATE: `__main__.py`, `main.py` router line, `tenancy.py` allow-list line, OpenAPI types.

---

### Task 1: Each data module deletes its own rows for the current Business (CORE)

**Files:**
- Modify: `backend/app/modules/{bookings,inbox,accounts,business}/service.py` (add `delete_business_rows`); a module's `repository.py` only if it lacks a helper
- Modify: `backend/tests/integration/conftest.py` (add `tenant_row_counts`)
- Test: `backend/tests/integration/test_delete_business_rows.py`

**Interfaces:**
- Each `delete_business_rows(session: Session) -> None` runs inside `tenant_scope(business_id)`, deletes ONLY that Business's rows, never commits:
  - bookings: `bookings`, then `price_quotes` (`bookings.quote_id` points at `price_quotes`)
  - inbox: `messages`, `conversations`, `visitor_tokens`, `customers`
  - accounts: `invites`; read member user ids from `memberships`; delete their `sessions`; `memberships`; those `users`
  - business: `closed_days`, `working_hours`, `services`, then the `businesses` row with id `current_business_id()`
- Call order (foreign keys): bookings → inbox → accounts → business. Each docstring says which module must run before it.
- `tenant_row_counts(session, business_id) -> dict[str, int]` (conftest): for every table in `Base.metadata` with a `business_id` column, `count(*)` for that Business; plus key `"users"` = users with a membership in it.

- [ ] **Step 1: Failing test** `test_deletes_only_this_business`: seed solo + team (`seed_business`); give solo one phone Booking (`inbox_service.create_phone_booking`, first slot of `bookings_service.list_free_slots`) and one chat (`receive_message` via `WebchatChannel`). Snapshot `tenant_row_counts` for team. In `tenant_scope(solo.business_id)` call the four deletes in order. Assert: every solo count is 0, no `businesses` row for solo, no user `owner.solo@example.com`; team counts unchanged.
- [ ] **Step 2: Run, expect FAIL** — `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest tests/integration/test_delete_business_rows.py -v` → AttributeError.
- [ ] **Step 3: Implement** with `<Repo>(session).delete_where()`; global tables via plain `delete(...)` with `where id in <ids from this Business>`, commented.
- [ ] **Step 4: Run, expect PASS;** `uv run lint-imports` green.
- [ ] **Step 5: Commit** `feat(backend): each module can delete one Business's rows (#41)`.

### Task 2: Demo chats and Bookings (STANDARD)

**Files:**
- Modify: `backend/app/modules/demo/data.py` (add `SeedChat`, `DEMO_CHATS`, `DEMO_PHONE_INS`)
- Modify: `backend/app/modules/demo/seed.py` (`SeededBusiness` gets `owner: Actor`)
- Create: `backend/app/modules/demo/chats.py`
- Test: `backend/tests/integration/test_demo_chats.py`, extend `backend/tests/unit/test_demo_data.py`

**Interfaces:**
- `SeedChat` (frozen): `customer_says: str`, `agent_says: str`, `outcome: Literal["open", "handoff", "booked", "requested"]`, `service: str` (a Service name of that Business); for `requested` only: `customer_name: str | None = None`, `customer_phone: str | None = None`, `address: str | None = None`.
- `DEMO_CHATS: dict[str, tuple[SeedChat, ...]]` — keys `"solo"`, `"team"`, one chat per outcome. `DEMO_PHONE_INS: dict[str, tuple[tuple[str, str], ...]]` — one (name, phone) per Business.
- `seed_activity(session: Session, seeded: SeededBusiness) -> None`, inside `tenant_scope(seeded.business_id)`, using `seeded.owner`:
  - each chat: `channel = WebchatChannel(new_token())` (`core.tokens`); `saved, _ = receive_message(session, channel, ChatSendIn(body=..., client_message_id=uuid4()), "127.0.0.1")`; `cid = channel.find_conversation(session).id`; `agent_chat.save_agent_reply(session, cid, saved.seq, agent_says)`; then
    - `handoff`: `inbox_service.take_over(session, owner, cid)`
    - `booked`: `inbox_service.create_conversation_booking(session, owner, cid, ConversationBookingIn(...))`
    - `requested`: `agent_chat.save_booking_details(session, cid, BookingDetailsIn(name=, phone=, address=, service_id=str(id)))` → `bookings_service.quote_price` → `accept_quote` → first of `free_slots_for_chat` → `bookings_service.create_request(session, RequestChoice(...), lambda: agent_chat.lock_chat_for_request(session, cid))`
  - phone-ins: `inbox_service.create_phone_booking(session, owner, PhoneBookingIn(...))`.
  - Slot = first free slot right now, read again before each Booking.
  - Team (2+ Technicians): each confirmed Booking names `technician_membership_id=accounts_service.active_technician_ids(session)[i]`, a different `i` each time; solo passes None.
  - Raise `RuntimeError` when `save_agent_reply` returns None or `accept_quote` returns False (no silent no-op).
- `seed_business` otherwise unchanged (evals use it alone).

- [ ] **Step 1: Unit test** `test_demo_chats_are_fake_and_valid`: each chat's `service` exists in its Business; names start with "Demo"; phones pass `normalize_phone`; all phones in one Business differ (a shared phone merges Customers); both keys have all four outcomes; every `requested` chat has name, phone, address.
- [ ] **Step 2: Integration tests** `test_seed_activity_fills_the_dashboard[solo|team]`: `seeded = seed_business(...)`; `seed_activity(session, seeded)`; with `seeded.owner`: `waiting_requests` has 1; `count_needs_human(...).count == 1`; `count_confirmed_starting_between` over the next 14 days == 2; `list_inbox` has 4 rows; `job_queue` got no jobs. `test_seed_activity_late_on_saturday`: monkeypatch `business_service._now` to 2026-12-19 17:50 Asia/Kolkata; seed works; every confirmed Booking starts 2026-12-21.
- [ ] **Step 3: Run, expect FAIL.**
- [ ] **Step 4: Implement.**
- [ ] **Step 5: Run, expect PASS**, plus `tests/integration/test_demo_seed.py` and `evals/tests`.
- [ ] **Step 6: Commit** `feat(backend): demo chats, Booking Requests and Bookings (#41)`.

### Task 3: The reset command (CORE)

**Files:**
- Create: `backend/app/modules/demo/reset.py`, `backend/app/modules/demo/__main__.py`
- Modify: `backend/app/modules/accounts/service.py` (add `business_id_for_email`)
- Test: `backend/tests/integration/test_demo_reset.py`

**Interfaces:**
- `accounts_service.business_id_for_email(session, email: str) -> uuid.UUID | None` — caller is inside `system_scope`.
- `reset.seed_demo(session) -> dict[str, SeededBusiness]` — each spec in `SEED_BUSINESSES`: `seed_business` (random password) + `seed_activity`.
- `reset.delete_demo(session) -> int` — in `system_scope("seed")` find each `spec.owner_email`'s Business; for each, in `tenant_scope(id)`, Task 1's four deletes in order. Returns how many it deleted.
- `reset.reset_demo(session) -> dict[str, SeededBusiness]` = `delete_demo` + `seed_demo`; logs `"demo reset"` with `deleted=<n>` (no emails).
- `python -m app.modules.demo reset` — the only command (reset on an empty DB just seeds). `Session(get_engine())` + `session.begin()`; prints `seeded 2 demo Businesses` and each `/c/<slug>`.

- [ ] **Step 1: Tests** — `test_reset_on_empty_database_seeds`; `test_reset_returns_demo_to_seeded_state` (reset; add a Service + a team reply to solo; reset → solo Services == seed's, new ids, `tenant_row_counts` == first reset's); `test_reset_leaves_real_businesses_alone` (a `sign_up_owner` Business with a Service: counts equal before/after); `test_reset_with_only_one_demo_business`; `test_reset_audits_with_seed_scope` (caplog caller `seed`).
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.**
- [ ] **Step 5: Commit** `feat(backend): demo reset command (#41)`.

### Task 4: Demo log-in (CORE)

**Files:**
- Modify: `backend/app/core/tenancy.py` (`"demo_login"` in `SYSTEM_SCOPE_CALLERS`)
- Modify: `backend/app/modules/accounts/service.py` (add `start_session_for_email`; move router `_me` here as `me_response`); `accounts/router.py` uses it
- Create: `backend/app/modules/demo/router.py`; Modify: `backend/app/main.py`
- Modify: `backend/tests/integration/test_tenant_isolation.py` (`NO_TENANT_DATA` += `("POST", "/api/v1/demo/login")`)
- Modify: `frontend/src/components/LoginForm.tsx`, `LoginForm.test.tsx`, `frontend/openapi.json`, `frontend/src/api/schema.d.ts`
- Test: `backend/tests/integration/test_demo_login.py`

**Interfaces:**
- `accounts_service.start_session_for_email(session, email) -> tuple[str, Actor]` — `system_scope("demo_login")` lookup; `InvalidCredentials` if no active member.
- `accounts_service.me_response(session, actor) -> MeResponse`.
- `POST /api/v1/demo/login`, `operation_id="demo_log_in"`, responses 401/404/429 → `MeResponse` + cookie. Ends the old session first. 404 `demo_off` unless `app_env in {"local","dev","demo"}`. Counts `_login_limiters()[1].hit(ip)` (log-in IP limit) → `TooManyAttempts`. Logs in as `SEED_BUSINESSES["solo"].owner_email`.
- Frontend: secondary `Button` "Demo log-in" (outside `<form>`, `type="button"`) → `api.POST("/api/v1/demo/login")`; data → `router.replace(landingPath(data.permissions))`; else backend message in the `role="alert"` line.

- [ ] **Step 1: Backend tests** — env via `monkeypatch.setattr(get_settings(), "app_env", ...)`. Fixture `committed_demo`: commit `reset_demo`; teardown `delete_demo` + commit. `test_demo_login_opens_the_solo_owner` → 200, `"owner" in roles`, `/me` 200. `test_demo_login_is_off_outside_demo[None|staging]` → 404 `demo_off`. `test_demo_login_before_seed` (calls `delete_demo` + commit first) → 401.
- [ ] **Step 2: Frontend tests** — "Demo log-in logs in and opens the landing page"; "shows the backend message when demo log-in is off".
- [ ] **Step 3: Run, expect FAIL** (backend WSL; frontend `npx vitest run src/components/LoginForm.test.tsx` in PowerShell).
- [ ] **Step 4: Implement.** Types: in `backend/` `uv run python -m app.export_openapi ../frontend/openapi.json`; in `frontend/` `npm run gen:api`.
- [ ] **Step 5: Run, expect PASS;** `lint-imports`, `npm run lint`, `npm run typecheck`.
- [ ] **Step 6: Commit** `feat: Demo log-in as the solo Owner (#41)`.

### Task 5: Deploy runs the reset; story done

- Modify: `infra/demo/deploy.sh` — step 4 after `up --wait`: `docker compose run --rm --no-deps backend python -m app.modules.demo reset`; on failure print `demo reset failed: the new version runs with the old demo data` and exit 1.
- Modify: `_bmad-output/implementation-artifacts/sprint-status.yaml` → story done, `epic-8: in-progress`.

- [ ] **Step 1:** `bash -n infra/demo/deploy.sh` → no output.
- [ ] **Step 2:** Full `uv run pytest` (WSL) + `npm test` (Windows) → green.
- [ ] **Step 3: Commit** `chore: deploy resets the demo data (#41)`.
