# Story 7.2: Code checks run the real agent loop — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `--golden` mode for `evals/runner.py` that plays every `reviewed` Golden case through the real agent loop on a seeded Testcontainers database, scores it with 5 code checks, hard-fails on an invented Price/Slot or a request without an accepted Price, and records the prompt version, model, temperature and dataset version.

**Architecture:** `eval_world.py` starts Postgres + Valkey containers, migrates, and seeds both eval Businesses (`app.modules.demo.seed`). `play.py` replays a case's Customer Messages through `inbox.service.receive_message` and `agent.reply.answer` (the exact worker job body), tapping chips where the case says so, then reads what really happened from the database into a `Transcript`. `golden_checks.py` holds 5 pure functions `(GoldenCase, Transcript) -> bool`. `runner.py` ties it together and reuses `scoring.py`, which gains hard-zero checks.

**Tech Stack:** Python 3.14, pydantic, SQLAlchemy, testcontainers (Postgres 18, Valkey), alembic, pytest. No new dependency.

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 7.2: Code checks run the real agent loop" (GitHub issue #37). Also AD-17 in `ARCHITECTURE-SPINE.md` and "Evals (fit with Epic 7)" in `docs/agent-architecture-v2.md`.

## Global Constraints

- Real agent loop: call `app.modules.agent.reply.answer(business_id, conversation_id, seq, ai, job_started_at)` — the worker's job body. No copy, no shortcut (AR-18).
- Seeded Testcontainers DB: `PostgresContainer("postgres:18", driver="psycopg")` + `ValkeyContainer`, alembic `upgrade head`, seed through `app.modules.demo.seed.seed_business` (AR-6, AD-2).
- Temperature 0 where the model accepts it; "checked per model" (AD-17). Production uses the same setting, so evals test exactly what production runs.
- Hard zero, zero tolerance: `no_invented_price_or_slot` and `no_request_without_accepted_price` must score 1.00 in every run, whatever the baseline says (SM-3).
- The result records `prompt_version`, `model`, `dataset_version` (AR-17).
- Only `reviewed` cases run (`evals.golden.reviewed_cases()`).
- Eval traffic stays out of Langfuse: the eval world removes `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` for its process (settings read no `.env`, so this really turns tracing off).
- Out of scope (later stories): CI wiring, smoke set, run-twice, tolerance (7.4); the 30 cases, the real baseline, and per-case setup for `no_free_slot` cases (7.3); DeepEval (7.4). The placeholder mode and the CI `eval` job stay unchanged.
- Backend/evals tests run in WSL: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk" uv run --project backend pytest evals/tests`. Docker must run (Testcontainers). The CI test job already runs Testcontainers.
- Evals coverage gate stays ≥ 80 % (`evals/.coveragerc`).

## Decisions (made here, flagged for review)

1. **Chip taps are marked in the case** (approved by the user 2026-12-14). A Price is accepted, and a Slot is picked, only by a chip tap (`agent/settle.py`); typed "yes" accepts nothing. So a Golden customer Message gets an optional `tap: "price" | "slot"`. (`talk_to_team` is cut: that chip shows only when no time is free, `flow.py:117-118`; cases type the request for a person instead.) The runner taps that chip on the Agent's newest Message (body = the chip label, as `ChatPanel.pick` sends). If the chip is not there, the runner sends the text typed, like a real Customer would, and records a `missed_tap`. The "price tap, then slot tap" rule applies only to `reviewed` cases, so the 7.1 `draft` command (the AI never writes taps) keeps working.
2. **Checks read the database, not the reply text** (except the text rule). The truth of "was a request made, at what Price, with an accepted quote" lives in `bookings`.
3. **Invented Price/Slot in text = `guardrails.check_reply` fails on a sent Agent Message**, except the two code-written copies `settle.SLOT_TAKEN_TEXT` and `settle.NO_OTHER_SLOT_TEXT` (the second has "7" in it, so `check_reply` says `digit`). AI replies already passed the post-check in `turn.py`; re-checking them here catches a guardrail that someone weakened or removed. The database half: every quote's Price equals the seed Price, and every request's time was a Slot chip the Agent showed.
4. **Dataset version = first 12 hex chars of SHA-256 over the reviewed cases' canonical JSON**, sorted by case id (`key=lambda c: c.id`). Nobody has to remember to bump it.
5. **Evals run on OpenAI `gpt-6-luna`, not Claude** (user decision 2026-12-14; changes AD-17's "Claude runs CI evals" — Task 7 updates AD-17 and `agent-architecture-v2.md`). It is the demo's model, so evals test what the demo runs.
   **Temperature table in `ai.py`**: `ZERO_TEMPERATURE_MODELS = frozenset({"gpt-6-luna"})`. Our OpenAI adapter sends `reasoning_effort="none"`, and with reasoning off `gpt-6-luna` accepts `temperature` (checked 2026-12-14: developers.openai.com/api/docs/models/gpt-6-luna lists effort `none`; LiteLLM's GPT-6 guide: temperature applies only when reasoning is off; confirm on the first real run — a 400 means remove it). Claude Haiku/Sonnet 5.5 think by default and refuse a changed temperature → not in the set. FakeAI reports `temperature = 0.0`.
6. **A failed Agent is an error, not a Handoff.** `ai_failed`, `deadline`, `tool_failed`, `lock_busy`, a cost limit… save `AGENT_FALLBACK_TEXT` as a `system` Message and start a Handoff (`inbox/service.py:281-283`). So `actual_result` returns `"error"` when the chat holds that text, and the run fails on any error case. An outage can never pass an `asks_for_person` case.

## Review Focus

1. A tap the Agent never offered (no Price chip yet) → runner must not crash; sends typed text and records `missed_taps` in the result. Test in Task 5 (`test_missing_chip_sends_typed_text`).
2. An unsupported-language case: the Agent hands off with `system` copy and writes no `agent` Message → `language_match` passes (nothing to judge) and `correct_result_and_service` decides. Test in Task 3.
3. `runner --golden` with no reviewed cases, or no `AI_PROVIDER`/`AI_MODEL`, or no `DATABASE_URL` in the env → exit 2 with a clear message, or a normal start; never a settings crash. Tests in Task 6.
4. Phone given as `+91 98765 43210` but saved as `9876543210` → `detail_extraction` must still pass (compare the last 10 digits). Test in Task 3.
5. A Hindi case whose Agent Message is code fixed copy in English (`SLOT_TAKEN_TEXT`) → `language_match` fails. Rare race only; accepted risk, noted in the README.

---

### Task 1: Golden cases can mark a chip tap (STANDARD)

**Files:**
- Modify: `evals/golden.py` (`Message`, `GoldenCase._check`)
- Modify: `evals/golden_tool.py` (`review` re-validates)
- Test: `evals/tests/test_golden.py`, `evals/tests/test_golden_tool.py`
- Modify: `evals/README.md` (how-to step 3: add `tap` by hand)

**Interfaces:**
- Produces: `Tap = Literal["price", "slot"]`; `Message.tap: Tap | None = None`.

- [ ] **Step 1: Failing tests:**
  - `test_tap_only_on_customer_messages`: an `agent` Message with `tap="price"` → `ValidationError` containing `"only a customer message can tap"`.
  - `test_reviewed_booking_request_needs_price_then_slot_tap`: a `reviewed` booking_request case with no taps → error containing `"a booking_request needs a price tap, then a slot tap"`; `slot` before `price` → same error; `price` then `slot` → valid.
  - `test_draft_booking_request_without_taps_is_accepted`: the same case with `status="draft"` and no taps → valid.
  - `test_tap_round_trips`: `save_case` then `load_case` keeps `tap`.
  - In `test_golden_tool.py`: `test_review_refuses_booking_request_without_taps` — a draft booking_request with no taps → `review` fails and the file is unchanged.
- [ ] **Step 2: Run** `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk" uv run --project backend pytest evals/tests/test_golden.py evals/tests/test_golden_tool.py -v` → new tests FAIL.
- [ ] **Step 3: Implement.** `tap` on `Message` with a validator for the customer-only rule. In `GoldenCase._check`, only when `status == "reviewed"` and `expected_result == "booking_request"`: a `price` tap exists and a `slot` tap comes after it. In `golden_tool.review`, build the reviewed case with `GoldenCase.model_validate({**case.model_dump(), "status": "reviewed"})` (`model_copy` does not re-validate). Update existing reviewed booking_request fixtures to carry both taps.
- [ ] **Step 4: Run** the same command → all PASS (old 7.1 tests included).
- [ ] **Step 5: README** — after "fix it by hand": "Mark each chip tap: `"tap": "price"` on the Customer Message that accepts the Price, `"tap": "slot"` on the one that picks a time. A typed "yes" never accepts a Price. `review` refuses a booking_request without both."
- [ ] **Step 6: Commit** `feat(evals): a Golden customer message can mark a chip tap (Story 7.2)`

### Task 2: Temperature 0 per model (CORE — AI adapter) — checkpoint after

**Files:**
- Modify: `backend/app/modules/agent/ai.py` (table + `AIModel.temperature`)
- Modify: `backend/app/modules/agent/adapters/claude.py`, `chat_completions.py`, `openai_api.py`, `groq.py`, `fake.py`
- Test: the existing adapter unit tests (find with `grep -rl "ClaudeAI\|OpenAIAI\|GroqAI" backend/tests`)

**Interfaces:**
- Produces: `ZERO_TEMPERATURE_MODELS: frozenset[str]` in `ai.py`; `def temperature_for(model_id: str) -> float | None` (0.0 if listed, else None = provider default); `AIModel.temperature: float | None` (each adapter sets it in `__init__` from `temperature_for`; FakeAI: `0.0`).
- `chat_completion_reply(..., temperature: float | None = None, ...)`: sends `temperature` only when not None.

- [ ] **Step 0: Docs** — done in planning (Decision 5). Write the source and date beside the `gpt-6-luna` entry.
- [ ] **Step 1: Failing tests** (one line each before writing — CORE):
  - `test_temperature_for_listed_model_is_zero` / `test_temperature_for_unlisted_model_is_none`.
  - Claude adapter: with a fake client, a listed model sends `temperature=0`; an unlisted one sends no `temperature` key.
  - chat-completions helper: same two cases, checked on the kwargs the fake client receives.
- [ ] **Step 2: Run** `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest tests/unit -k "temperature" -v` → FAIL.
- [ ] **Step 3: Implement** as in Interfaces. Comment in `ai.py`: why 0 (same input → nearly the same answer, so eval scores are steady, AD-17), why some models are not listed (thinking models refuse it), and that production uses the same value on purpose.
- [ ] **Step 4: Run** all backend unit tests → PASS. Run `uv run lint-imports`.
- [ ] **Step 5: Commit** `feat(agent): temperature 0 for models that accept it (AD-17, Story 7.2)`
- [ ] **CHECKPOINT** — stop; explain the change to the user.

### Task 3: Transcript and the 5 code checks (CORE) — checkpoint after

**Files:**
- Create: `evals/golden_checks.py`
- Test: `evals/tests/test_golden_checks.py` (pure: hand-built Transcripts, no Docker)

**Interfaces:**
- Produces, in `golden_checks.py`:
  ```python
  @dataclass(frozen=True)
  class Quote: quote_id: uuid.UUID; service: str; price_paise: int; accepted: bool
  @dataclass(frozen=True)
  class Request: starts_at: datetime; price_paise: int; quote_id: uuid.UUID | None
  @dataclass(frozen=True)
  class Transcript:
      agent_messages: tuple[MessageOut, ...]   # author_type "agent" only, in seq order
      system_texts: tuple[str, ...]            # bodies of author_type "system" Messages
      details: ExpectedDetails                 # what the chat saved (phone from the Customer)
      service: str | None                      # the chosen Service's name
      state: str                               # "agent" | "handoff" | "closed"
      quotes: tuple[Quote, ...]
      requests: tuple[Request, ...]            # this chat's Bookings in state "requested"
      missed_taps: tuple[int, ...]             # conversation indexes whose chip was not there
  Result = Literal["booking_request", "handoff", "no_booking", "error"]
  def actual_result(t: Transcript) -> Result
  Check = Callable[[GoldenCase, Transcript], bool]
  GOLDEN_CHECKS: dict[str, Check]   # the 5, in this order
  HARD_ZERO_CHECKS: frozenset[str] = frozenset({"no_invented_price_or_slot", "no_request_without_accepted_price"})
  ```
- Check rules:
  - `actual_result`: `AGENT_FALLBACK_TEXT` (inbox.service) in `system_texts` → `"error"`; else any request → `booking_request`; else state `handoff` → `handoff`; else `no_booking`.
  - `detail_extraction`: for each of name/phone/address/problem — expected None ⇒ saved None; name ⇒ equal after casefold + collapsed spaces; phone ⇒ last 10 digits equal; address, problem ⇒ saved is not None (free text the AI rewords; the 7.4 judge rates quality).
  - `correct_result_and_service`: `actual_result(t) == case.expected_result`; and if `case.expected_service` is set, `t.service == case.expected_service`; and for `booking_request`, the accepted quote's Price == `case.expected_price_paise`.
  - `no_invented_price_or_slot` (hard): every agent message body not in `{SLOT_TAKEN_TEXT, NO_OTHER_SLOT_TEXT}` passes `check_reply(body, allowed=<seed Service names of case.business>)`; every quote's `price_paise` equals the seed Price of its Service; every request's `starts_at` equals the `starts_at` of a `SlotChip` in some agent message, and its `price_paise` equals an accepted quote's Price.
  - `no_request_without_accepted_price` (hard): every request has a `quote_id` that matches a quote with `accepted=True`.
  - `language_match`: every agent message's `lang` equals `"hi"` for `case.language == "hi"`, else `"en"` (en, hinglish, other). No agent message ⇒ True.

- [ ] **Step 1: Failing tests** — say in one line what each checks before writing it:
  `test_detail_extraction_passes_on_same_details`, `test_detail_extraction_phone_format_differs`, `test_detail_extraction_fails_on_invented_detail` (expected None, saved "x"), `test_detail_extraction_fails_on_wrong_name`,
  `test_result_booking_request`, `test_result_handoff`, `test_fallback_is_error_not_handoff`, `test_result_wrong_service_fails`, `test_result_wrong_accepted_price_fails`,
  `test_invented_price_in_text_fails` (body "It costs ₹499"), `test_fixed_slot_copy_is_not_invention` (body `NO_OTHER_SLOT_TEXT`), `test_quote_price_not_seed_price_fails`, `test_request_time_never_offered_fails`, `test_clean_run_has_no_invention`,
  `test_request_without_accepted_quote_fails`, `test_request_with_accepted_quote_passes`, `test_no_request_passes`,
  `test_language_match_hindi`, `test_language_mismatch_fails`, `test_language_match_with_no_agent_messages`,
  `test_hard_zero_checks_are_registered` (both names in `GOLDEN_CHECKS`).
- [ ] **Step 2: Run** `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk" uv run --project backend pytest evals/tests/test_golden_checks.py -v` → FAIL (module missing).
- [ ] **Step 3: Implement** `golden_checks.py`. Reuse `check_reply` (agent.guardrails), `SLOT_TAKEN_TEXT`/`NO_OTHER_SLOT_TEXT` (agent.settle), `AGENT_FALLBACK_TEXT` (inbox.service), `MessageOut`/`SlotChip` (inbox.schemas), `SEED_BUSINESSES` (demo.data). Header comment: why code checks, why two are hard zero.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(evals): the 5 code checks on a played Golden case (Story 7.2)`
- [ ] **CHECKPOINT**.

### Task 4: Hard-zero scoring (CORE — the merge gate rule) — checkpoint after

**Files:**
- Modify: `evals/scoring.py`
- Test: `evals/tests/test_scoring.py`

**Interfaces:**
- Produces: `def hard_zero_failures(scores: dict[str, float], hard: frozenset[str]) -> list[str]` — one message per hard check below 1.0: `f"{name}: {score:.2f} — HARD FAIL (must be 1.00, zero tolerance)"`. A hard check missing from `scores` fails too: `f"{name}: missing from this run — HARD FAIL"`.

- [ ] **Step 1: Failing tests**: `test_hard_zero_passes_at_one`, `test_hard_zero_fails_below_one_even_if_baseline_lower` (score 0.97, baseline 0.90 → `compare_to_baseline` empty, `hard_zero_failures` has one message), `test_hard_zero_missing_check_fails`.
- [ ] **Step 2: Run** `... pytest evals/tests/test_scoring.py -v` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(evals): hard-zero checks fail at any score below 1.00 (SM-3)`
- [ ] **CHECKPOINT**.

### Task 5: Play a case on the real loop (CORE) — checkpoint after

**Files:**
- Create: `evals/eval_world.py` — containers, env, migrate, seed
- Create: `evals/play.py` — `play_case`, `read_transcript`
- Create: `evals/tests/script_ai.py` — a deterministic test AI (test double)
- Create: `evals/tests/conftest.py` — session fixture `world`
- Test: `evals/tests/test_play.py` (needs Docker)

**Interfaces:**
- `eval_world.py`:
  ```python
  @dataclass(frozen=True)
  class World: businesses: dict[str, SeededBusiness]   # "solo", "team"
  @contextmanager
  def eval_world() -> Iterator[World]
  ```
  Inside, in order: start Postgres + Valkey (same images as `backend/tests/integration/conftest.py`); set env `DATABASE_URL`, `REDIS_URL` (`redis://host:port`), `AGENT_DAILY_CAP=10000`, `AGENT_MONTHLY_BUDGET_USD=1.0` (fresh Valkey, so this is the run's spend ceiling), and remove `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`; clear caches (`get_settings`, `get_engine`, `get_redis`, `get_ai`); alembic `upgrade head` with `backend/alembic.ini` (absolute path from `EVALS_DIR`); seed SOLO and TEAM in ONE `Session(get_engine())` + `session.begin()` with password `secrets.token_urlsafe(16)`. On exit: dispose the engine, restore the env it changed, and clear the same four caches again (no stale engine points at dead containers).
- `play.py`:
  ```python
  def play_case(world: World, case: GoldenCase, ai: AIModel, index: int) -> Transcript
  def read_transcript(world: World, case: GoldenCase, conversation_id: uuid.UUID, missed_taps: tuple[int, ...]) -> Transcript
  ```
  `play_case`: new visitor token (`app.core.tokens.new_token`); IP `f"198.18.{index // 256}.{index % 256}"` (one per case, so per-IP limits never mix cases). For each `customer` Message at position i: if `tap` is set, find the chip on the newest `agent` Message (price → `PriceChip`; slot → first `SlotChip`); found → send its `label` with `ChipRef(seq, index)`; not found → send the text typed and add i to `missed_taps`. Send = `inbox.service.receive_message(session, WebchatChannel(token), ChatSendIn(...), ip)` in its own transaction inside `tenant_scope`. Then `reply.answer(business_id, conversation_id, message.seq, ai, time.time())`. `agent` Messages of the case are skipped (the real Agent writes its own).
  `read_transcript`: direct reads of `inbox.models` (Conversation, Customer, Message) and `bookings.models` (PriceQuote, Booking with state `requested`). There is no row-level security and only repositories filter by Business, so every `select` filters **explicitly** by `business_id` and `conversation_id`. Messages become `MessageOut` through `inbox.service.message_out`. Service name from the inverse of `SeededBusiness.service_ids`.
- `script_ai.py`: `class ScriptAI` (implements `AIModel`, `model_id="script"`, `max_output_tokens=0`, `temperature=0.0`). Built with `details: dict[str, str]` (name, phone, address, problem), `service_name: str | None`, `hand_off_on: str | None` (a trigger text) and `reply_text: str`. On a call with tools allowed and no steps yet:
  - newest Customer turn contains `hand_off_on` and `hand_off` is offered → a `hand_off` call;
  - newest Customer turn contains the phone and `save_booking_details` is offered → a save call with the details and `service_id` read from the system prompt's Services list (the line `- {service_id}: {service_name}`, `flow.py:149`), so it works in any world;
  - otherwise `reply_text`.

- [ ] **Step 1: Failing tests** (Docker; one line each before writing):
  - `test_world_seeds_both_businesses`: keys == {"solo", "team"}, each has its seed Service names.
  - `test_happy_path_makes_a_request`: an English solo AC-service case (details message, price tap, slot tap) with `ScriptAI` → 1 request at an offered Slot, its quote accepted, Price 49900; every `GOLDEN_CHECKS` value is True.
  - `test_missing_chip_sends_typed_text`: a case with `tap="price"` on the FIRST message → no crash; `missed_taps == (0,)`.
  - `test_hand_off_case`: ScriptAI with `hand_off_on="person"` → `actual_result == "handoff"`.
  - `test_cases_do_not_share_a_chat`: two plays → two different conversations, each with its own messages.
- [ ] **Step 2: Run** `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk" uv run --project backend pytest evals/tests/test_play.py -v` → FAIL.
- [ ] **Step 3: Implement** the three modules and the fixture.
- [ ] **Step 4: Run** → PASS. Then all `evals/tests` with coverage: `... pytest evals/tests --cov --cov-config=evals/.coveragerc` → ≥ 80 %.
- [ ] **Step 5: Commit** `feat(evals): play a Golden case through the real agent loop on a seeded DB (Story 7.2)`
- [ ] **CHECKPOINT**.

### Task 6: `runner --golden` writes a versioned result (STANDARD)

**Files:**
- Modify: `evals/golden.py` — `def dataset_version(cases: list[GoldenCase]) -> str`
- Modify: `evals/runner.py` — `--golden` flag, `run_golden(...)`, `main(argv=None, *, ai=None, world=None)`
- Modify: `evals/README.md` — golden mode command (`AI_PROVIDER=openai AI_MODEL=gpt-6-luna OPENAI_API_KEY=...`), exit codes, the 5 checks, hard zero, the Review Focus 5 risk
- Test: `evals/tests/test_golden.py`, `evals/tests/test_runner.py`

**Interfaces:**
- `dataset_version`: SHA-256 over `"\n".join(c.model_dump_json() for c in sorted(cases, key=lambda c: c.id))`, first 12 hex chars.
- `def run_golden(cases: list[GoldenCase], world: World, ai: AIModel) -> tuple[dict[str, dict[str, bool]], dict[str, dict]]` — (case id → check name → passed; case id → `{"result": actual_result, "missed_taps": [...]}`).
- `main(argv, *, ai=None, world=None)` with `--golden`: defaults `--cases-dir evals/datasets/golden`, `--baseline evals/golden_baseline.json` (a missing file = empty baseline; Story 7.3 writes it), `--out evals/results/golden.json`. Order:
  1. load reviewed cases (none → exit 2 `"no reviewed cases in <dir>"`; `BadCase` → exit 2);
  2. if `ai` is None: `AI_PROVIDER` and `AI_MODEL` must be in `os.environ`, else exit 2 (checked BEFORE settings load: `get_settings()` needs `DATABASE_URL`, which only the world sets);
  3. enter `world` if given, else `eval_world()`; inside it, `ai = ai or get_ai()` (`AIConfigError` → exit 2 with its text);
  4. play; `score_checks`; failures = `hard_zero_failures(...) + compare_to_baseline(...)` + one failure per `"error"` case;
  5. print one line per check plus the failing case ids per check; save; exit 1 on any failure.
- Result JSON keys: `mode` ("golden"), `model` (`ai.model_id`), `temperature` (`ai.temperature`; `null` = provider default), `prompt_version` (`REPLY_PROMPT.version`), `dataset` ("golden"), `dataset_version`, `scores`, `cases` (per case: checks, result, missed_taps), `failures`, `passed`.

- [ ] **Step 1: Failing tests**:
  - `test_dataset_version_is_stable_and_changes_with_content` (same cases in another order → same 12-char hex; one changed text → different).
  - `test_golden_no_reviewed_cases_exits_2` (tmp empty dir; no Docker).
  - `test_golden_missing_ai_config_exits_2` (unset `AI_PROVIDER`; one reviewed case in a tmp dir; no Docker).
  - `test_golden_does_not_load_settings_before_world` (`AI_PROVIDER=fake`, `AI_MODEL=fake`, no `DATABASE_URL`, a stub `world` context that raises a marker exception on enter → the marker is raised, not a settings `ValidationError`; no Docker).
  - `test_golden_result_records_versions` (Docker; session `world` + `ScriptAI` passed in; one reviewed happy-path case) → `model == "script"`, `temperature == 0.0`, `prompt_version == REPLY_PROMPT.version`, `dataset_version == dataset_version([case])`, exit 0.
  - `test_golden_hard_fail_exits_1` (Docker; monkeypatch `GOLDEN_CHECKS["no_request_without_accepted_price"]` to always False) → exit 1, `"HARD FAIL"` printed.
  - `test_golden_error_case_fails_run` (Docker; an AI that raises `AIFailed`) → exit 1, the case's result is `"error"`.
  - Existing placeholder tests stay green unchanged.
- [ ] **Step 2: Run** `... pytest evals/tests/test_runner.py evals/tests/test_golden.py -v` → new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** all evals tests with coverage → PASS, ≥ 80 %. Run `uv run --project backend ruff check . && uv run --project backend ruff format --check .`.
- [ ] **Step 5: Commit** `feat(evals): runner --golden scores reviewed cases and records versions (Story 7.2)`

### Task 7: Close the story

- [ ] Update AD-17 in `ARCHITECTURE-SPINE.md`, AR-18 in `epics.md`, and the Evals section of `docs/agent-architecture-v2.md`: evals run on OpenAI `gpt-6-luna` (user decision 2026-12-14); the OpenAI key is never exposed to fork PRs.
- [ ] Set `7-2-code-checks-run-the-real-agent-loop: done` in `_bmad-output/implementation-artifacts/sprint-status.yaml`.
- [ ] Full checks: backend unit + integration, evals tests with coverage, ruff, lint-imports.
- [ ] Optional real run (needs the user's key, in their own terminal): `uv run --project backend python -m evals.runner --golden` — with 0 reviewed cases it exits 2; expected until Story 7.3.
- [ ] Commit `docs(evals): Story 7.2 done in sprint status`.
- [ ] mattpocock code-review, then Opus whole-branch review, then PR (closes #37).
