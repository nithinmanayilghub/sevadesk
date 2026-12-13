# Story 7.1: Golden Dataset format and draft-and-review tool — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Two fake eval Businesses live in one seed module that both evals and the Epic 8 demo use; a Golden case has one checked JSON format; the builder turns a Scenario Card into a `draft` case with an LLM, fixes it by hand, and marks it `reviewed`; only `reviewed` cases are loaded for the runner.

**Architecture:** A new backend module `app/modules/demo` holds the seed DATA (`data.py`, pure values) and the seed ACTION (`seed.py`, which builds a Business only through module front doors inside an audited `system_scope("seed")`). The `evals` package gets `golden.py` (the case format as Pydantic models, checked against the seed data, plus load/save and the `reviewed` filter) and `golden_tool.py` (a CLI with `draft` and `review`). The draft calls the AI through our AI port (`AIModel.reply`), so the provider is an env var. Code, not the LLM, fills the expected Service, Price, result and language from the card and the seed data, so a draft can never carry an invented Price.

**Tech Stack:** Python 3.14, Pydantic 2, SQLAlchemy 2, pytest, Testcontainers (backend integration tests). Backend tests run in WSL.

**Spec:** `_bmad-output/planning-artifacts/epics.md` Story 7.1 (line ~1400); PRD FR-30 and addendum "Golden Dataset (source plan)"; AD-3 / AR-6 (audited `system_scope`, allow-list incl. "demo seed/reset; evals"); AD-17 / AR-18; `docs/agent-architecture-v2.md` "Evals (fit with Epic 7)". GitHub issue #36.

## Global Constraints

- Goldens live in `evals/datasets/golden/`, one file per case: `<case id>.json`.
- Case `status` is exactly `"draft"` or `"reviewed"`. Only `reviewed` cases are returned by `reviewed_cases()` (FR-30).
- Expected result is exactly one of `"booking_request"`, `"handoff"`, `"no_booking"`.
- Language is exactly one of `"en"`, `"hi"`, `"hinglish"`, `"other"` (`other` = an unsupported language, Story 7.3 scenario).
- Scenario tag is exactly one of `"happy_path"`, `"missing_details"`, `"price_question"`, `"discount_request"`, `"no_free_slot"`, `"asks_for_person"`, `"unsupported_language"` (Story 7.3's list).
- Fake data only (FR-30, DPDP): every seed email ends with `@example.com` (a domain reserved for examples). No password in code: the caller passes it in.
- The seed builds Businesses only through public functions (`business.service`, `accounts.service`, and `accounts.team.create_invite`), never repositories, models or routers (AD-2). Decision: `accounts.team` is the only place that makes an invite, so demo uses it; update the `team.py:3` comment to "team_router and the demo seed call this file". An import-linter `forbidden` contract enforces the rest for demo.
- New `system_scope` caller name: `"seed"` (shared by evals now and the Epic 8 demo later). Added to `SYSTEM_SCOPE_CALLERS` with a comment. It wraps ONLY the `sign_up` call (the moment a new Business appears), so a later wrong global lookup in the seed still fails loudly.
- The seed is not idempotent: a second run on the same database raises `EmailTaken`. Evals always seed a fresh database; Epic 8's reset must handle this.
- No commit inside the seed (AD-15): the caller owns the transaction.
- The draft calls the AI only through `AIModel.reply(..., may_call_tools=False)`. No provider SDK import in `evals/` (the AI port rule).
- The Price in a case always comes from `app.modules.demo.data`, never from the LLM.
- JSON files are written UTF-8, `ensure_ascii=False` (Hindi stays readable), `indent=2`, ending in a newline.
- CLI exit codes follow `evals/runner.py`: `0` ok, `2` bad input (missing/broken file, bad case, AI failure, file exists).
- No new dependency.
- Backend tests: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest <path> -q`. Evals tests: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk" uv run --project backend pytest evals/tests -q`.
- Lint stays green (CI runs all of these): in backend `uv run ruff check . && uv run lint-imports`; from the repo root `uv run --project backend ruff check evals` and `uv run --project backend ruff format --check .`.
- Evals coverage stays >= 80 % (`evals/.coveragerc`).

## Review Focus

1. **A hand edit breaks a case** (typo in a key, a Price that does not match the seed, `booking_request` with no Service). Expect: `review` refuses with the field and the reason, exit 2, and the file is unchanged. Tests: Task 2 `test_*_refused`, Task 3 `test_review_refuses_bad_case_and_keeps_file`.
2. **`draft` run twice for one card.** Expect: the second run refuses and does not overwrite the builder's hand fixes. Test: Task 3 `test_draft_never_overwrites`.
3. **A case id or card id with `/` or `..`.** Expect: refused by the id pattern before any path is built. Test: Task 2 `test_bad_id_refused`.
4. **The LLM answers with broken JSON, or wraps it in ```json fences, or the AI fails.** Expect: fences are removed; broken JSON or `AIFailed` gives a clear one-line error, exit 2, no file written. Tests: Task 3 `test_draft_strips_code_fences`, `test_draft_bad_json_writes_nothing`.
5. **A broken file sits in `golden/`.** Expect: loading names the file and fails; it never skips the file silently (a silent skip would shrink the dataset unseen). Test: Task 2 `test_broken_file_named`.

Known limit (not fixed here): the OpenAI and Groq adapters cap output at 1024 tokens (`AI_MAX_TOKENS`). A long Hindi conversation can be cut off and raise `AIFailed("cut-off")`. The prompt asks for at most 8 messages; if it still happens, the builder re-runs or uses Claude.

## Files

| File | Tag | Job |
|---|---|---|
| `backend/app/modules/demo/__init__.py` | BOILERPLATE | package marker |
| `backend/app/modules/demo/data.py` | STANDARD | the two fake Businesses, as frozen dataclasses |
| `backend/app/modules/demo/seed.py` | CORE | build one Business through front doors, inside `system_scope("seed")` |
| `backend/app/core/tenancy.py` | CORE | add `"seed"` to `SYSTEM_SCOPE_CALLERS` |
| `backend/pyproject.toml` | BOILERPLATE | import-linter: `app.modules.demo` on top of the layers |
| `backend/tests/unit/test_demo_data.py` | STANDARD | fake-data rules |
| `backend/tests/integration/test_demo_seed.py` | CORE | the seed really builds both Businesses |
| `evals/__init__.py` | BOILERPLATE | put `backend/` on `sys.path` so `import app` works |
| `evals/golden.py` | CORE | the case format + checks + load/save + `reviewed_cases` |
| `evals/golden_tool.py` | STANDARD | CLI: `draft <card id>`, `review <case id>` |
| `evals/prompts/draft.v1.md` | STANDARD | the draft prompt |
| `evals/datasets/scenario_cards.json` | STANDARD | 2 example cards (Story 7.3 adds the rest) |
| `evals/datasets/golden/.gitkeep` | BOILERPLATE | keeps the empty folder in Git |
| `evals/tests/test_golden.py`, `evals/tests/test_golden_tool.py` | CORE / STANDARD | tests |
| `evals/README.md` | BOILERPLATE | how to draft and review |

---

### Task 1: The eval Businesses, seeded through front doors (CORE — checkpoint after)

**Files:**
- Create: `backend/app/modules/demo/__init__.py`, `backend/app/modules/demo/data.py`, `backend/app/modules/demo/seed.py`
- Modify: `backend/app/core/tenancy.py:18-20` (`SYSTEM_SCOPE_CALLERS`), `backend/pyproject.toml:61` (layers)
- Test: `backend/tests/unit/test_demo_data.py`, `backend/tests/integration/test_demo_seed.py`

**Interfaces:**
- Produces (`app/modules/demo/data.py`):
  - `@dataclass(frozen=True) class SeedService: name: str; duration_minutes: int; price_paise: int`
  - `@dataclass(frozen=True) class SeedBusiness: key: Literal["solo", "team"]; name: str; owner_email: str; technician_emails: tuple[str, ...]; services: tuple[SeedService, ...]; open_days: tuple[str, ...]; opens: str; closes: str`, plus method `service(name: str) -> SeedService | None`. `opens`/`closes` are `"HH:MM"` text (`"09:00"`, `"18:00"`) because `DayIn`'s validators accept only text (`business/schemas.py:127-131`). `open_days` uses the `WeekIn` field names (`"monday"` … `"saturday"`).
  - `SEED_BUSINESSES: dict[str, SeedBusiness]` keyed `"solo"`, `"team"`.
- Produces (`app/modules/demo/seed.py`):
  - `@dataclass(frozen=True) class SeededBusiness: business_id: uuid.UUID; service_ids: dict[str, uuid.UUID]` (no chat slug: Story 7.2 adds what it needs)
  - `seed_business(session: Session, spec: SeedBusiness, password: str) -> SeededBusiness`

Exact data (prices in paise; open Monday–Saturday, 09:00–18:00, Sunday closed):

| key | name | owner_email | technician_emails | services (name, minutes, paise) |
|---|---|---|---|---|
| solo | `CoolBreeze AC Care` | `owner.solo@example.com` | none | `AC service` 60 49900; `AC gas refill` 90 249900 |
| team | `HomeFix Services` | `owner.team@example.com` | `tech1.team@example.com`, `tech2.team@example.com` | `Tap repair` 30 19900; `Fan installation` 45 34900; `Bathroom deep cleaning` 120 149900 |

- [ ] **Step 1: Write the unit test `backend/tests/unit/test_demo_data.py`**

```python
def test_only_fake_emails():
    for spec in SEED_BUSINESSES.values():
        for email in (spec.owner_email, *spec.technician_emails):
            assert email.endswith("@example.com")

def test_one_solo_one_team():
    assert SEED_BUSINESSES["solo"].technician_emails == ()
    assert len(SEED_BUSINESSES["team"].technician_emails) == 2

def test_service_names_unique_and_priced():
    for spec in SEED_BUSINESSES.values():
        names = [s.name for s in spec.services]
        assert len(names) == len(set(names))
        assert all(s.price_paise > 0 for s in spec.services)

def test_service_lookup():
    assert SEED_BUSINESSES["solo"].service("AC service").price_paise == 49900
    assert SEED_BUSINESSES["solo"].service("Tap repair") is None
```

- [ ] **Step 2: Run it; expect FAIL (`ModuleNotFoundError: app.modules.demo`)**
- [ ] **Step 3: Write `data.py` with the table above.** A comment at the top: "Fake data only (FR-30). Evals (Story 7.1) and the demo seed (Epic 8) both read this file, so the data lives in one place."
- [ ] **Step 4: Run it; expect PASS.**
- [ ] **Step 5: Write the integration test `backend/tests/integration/test_demo_seed.py`.** Use the `migrated_db` fixture and `with Session(get_engine()) as session:` (pattern: `test_expiry_sweep.py:34`). Never commit: closing the session rolls back, so the fixed emails do not clash between tests. Password: import `GOOD_PASSWORD` from `tests/integration/conftest.py`.

```python
def test_seed_builds_both_businesses(migrated_db):
    with Session(get_engine()) as session:
        solo = seed_business(session, SEED_BUSINESSES["solo"], PASSWORD)
        team = seed_business(session, SEED_BUSINESSES["team"], PASSWORD)
        assert solo.business_id != team.business_id
        with tenant_scope(team.business_id):
            active = {s.name: s.price_paise for s in business_service.list_active_services(session)}
            assert active == {"Tap repair": 19900, "Fan installation": 34900, "Bathroom deep cleaning": 149900}
            assert set(team.service_ids) == set(active)
            # owner + 2 technicians (the Owner also has the technician Role)
            assert len(accounts_service.active_technician_ids(session)) == 3
            hours = business_service.open_hours(session, [date(2026, 12, 14), date(2026, 12, 20)])  # Mon, Sun
            assert hours[date(2026, 12, 20)] is None
            assert hours[date(2026, 12, 14)] is not None
        with tenant_scope(solo.business_id):
            assert len(accounts_service.active_technician_ids(session)) == 1

def test_seed_writes_one_audit_line(migrated_db, caplog):
    caplog.set_level(logging.INFO, logger="app.core.tenancy")
    with Session(get_engine()) as session:
        seed_business(session, SEED_BUSINESSES["solo"], PASSWORD)
    callers = [r.caller for r in caplog.records if r.getMessage() == "system_scope entered"]
    assert callers.count("seed") == 1
```

- [ ] **Step 6: Run it; expect FAIL (`ImportError: seed_business`).**
- [ ] **Step 7: Red test, then add `"seed"` to `SYSTEM_SCOPE_CALLERS`.** First add `test_seed_is_an_allowed_caller` to `backend/tests/unit/test_tenancy.py`, in the style of `test_tenancy.py:78-86` (`with system_scope("seed"): require_system_scope()` does not raise). Run it: FAIL (`ValueError: 'seed' may not use system_scope`). Then add the caller with the comment `# seed (Story 7.1): makes the fake eval Businesses (and the Epic 8 demo ones).` Run: PASS.
- [ ] **Step 8: Write `seed.py`.** Order:
  1. `with system_scope("seed"):` `business_service.sign_up(session, SignupRequest(business_name=spec.name, email=spec.owner_email, password=password))` → `(response, token)`. Only this call is inside `system_scope("seed")`.
  2. `actor = accounts_service.resolve_session(session, token)`.
  3. `with tenant_scope(response.business_id):` — `create_service(...)` per Service (`is_active=True`); `replace_working_hours(session, actor, WeekIn(...))` with `DayIn(start_time=spec.opens, end_time=spec.closes)` for each day in `open_days`, `None` for the others; for each technician email `team.create_invite(session, actor, InviteRequest(email=..., roles=[Role.TECHNICIAN]))` then `accounts_service.accept_invite(session, invite.token, password)`.
  4. Return `SeededBusiness`. No commit.
  Module comment: why `sign_up` runs in `system_scope("seed")` — the audit log then shows a seed made this Business, not a real sign-up (AR-6); and why only that call — a wider scope would let a wrong global lookup pass silently.
- [ ] **Step 9: Run both test files; expect PASS.**
- [ ] **Step 10: Import rules.** In `backend/pyproject.toml`: (a) put `"app.modules.demo"` first in the `layers` list (demo may import every module; none may import demo); (b) add a `forbidden` contract "demo uses other modules only through their public functions": source `app.modules.demo`, forbidden every `models`, `repository` and `router`/`team_router` module of accounts, business, bookings, inbox, agent (`allow_indirect_imports = true`, like the others). Update the `accounts/team.py:3` comment. Run `uv run ruff check . && uv run ruff format --check . && uv run lint-imports`; expect all green.
- [ ] **Step 11: Commit** `feat(demo): two fake eval Businesses, seeded through front doors (Story 7.1)`.

**CHECKPOINT** — stop and explain Task 1 to the user (CORE).

---

### Task 2: The Golden case format (CORE — checkpoint after)

**Files:**
- Modify: `evals/__init__.py`
- Create: `evals/golden.py`, `evals/datasets/golden/.gitkeep`
- Test: `evals/tests/test_golden.py`

**Interfaces:**
- Consumes: `app.modules.demo.data.SEED_BUSINESSES`, `SeedBusiness.service(name)`.
- Produces (`evals/golden.py`):
  - `EVALS_DIR = Path(__file__).resolve().parent` (defined here; `golden_tool.py` imports it).
  - Type aliases `BusinessKey`, `Language`, `Scenario`, `ExpectedResult`, `Status` (Literal values from Global Constraints); ids use a pydantic `Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")` (pydantic matches the whole text, so `"a\n"` is refused too).
  - `class ScenarioCard(BaseModel)`: `id`, `business: BusinessKey`, `scenario: Scenario`, `service: str | None`, `language: Language`, `behavior: str` (non-blank), `expected_result: ExpectedResult`. A `booking_request` card must name a `service` (refused before any AI call).
  - `class Message(BaseModel)`: `role: Literal["customer", "agent"]`, `text: str` (non-blank).
  - `class ExpectedDetails(BaseModel)`: `name`, `phone`, `address`, `problem`, all `str | None = None` (None = the Customer never gave it). Same names as `inbox.schemas.BookingDetailsIn`.
  - `class GoldenCase(BaseModel)`: `id`, `status: Status`, `business`, `scenario`, `language`, `conversation: list[Message]`, `expected_details: ExpectedDetails`, `expected_service: str | None`, `expected_price_paise: int | None`, `expected_result`.
  - `class BadCase(Exception)` — message names the file and the reason.
  - `load_case(path: Path) -> GoldenCase`; `load_cases(folder: Path) -> list[GoldenCase]` (every `*.json`, sorted by name); `reviewed_cases(folder: Path = GOLDEN_DIR) -> list[GoldenCase]`; `save_case(case: GoldenCase, folder: Path, *, overwrite: bool) -> Path`; `GOLDEN_DIR = EVALS_DIR / "datasets" / "golden"`.

Rules (all models `extra="forbid"`, so a misspelled key is refused):
- `id` matches `CASE_ID` (cards and cases).
- `conversation` is non-empty and its first message is from the `customer`.
- `expected_service`, when set, must be a Service of that `business` in the seed data; `expected_price_paise` must then equal its seed Price. A Price without a Service is refused. `ScenarioCard.service` follows the same Service rule.
- `expected_result == "booking_request"` needs both `expected_service` and `expected_price_paise` (SM-3: no request without an accepted Price).
- `load_case`: the file name stem must equal `case.id`. Any read, JSON or validation error → `BadCase(f"{path.name}: {reason}")`.

- [ ] **Step 1: `evals/__init__.py`.** Append: insert `str(Path(__file__).resolve().parents[1] / "backend")` at the front of `sys.path` if missing. Comment: the backend is not an installed package; evals runs from the repo root and needs `import app` (seed data now, the real agent loop in Story 7.2).
- [ ] **Step 2: Write the failing tests `evals/tests/test_golden.py`.** A helper `good_case(**changes) -> dict` returns a valid `booking_request` case for `team` / `Tap repair` / 19900, with 2 messages (customer, agent), then applies `changes`.
  - `test_good_case_loads` — `GoldenCase.model_validate(good_case())` works.
  - `test_wrong_price_refused` — `expected_price_paise=20000` raises `ValidationError` mentioning `19900`.
  - `test_service_of_other_business_refused` — `expected_service="AC service"` on `team` is refused.
  - `test_request_without_price_refused` — `expected_price_paise=None` with `booking_request` is refused.
  - `test_price_without_service_refused` — `expected_service=None`, price 19900, result `handoff` is refused.
  - `test_unknown_key_refused` — an extra key `"expected_prise"` is refused.
  - `test_first_message_from_agent_refused` and `test_empty_conversation_refused`.
  - `test_bad_id_refused` — parametrized `"../x"`, `"a/b"`, `"A"`, `""`, `"a\n"`.
  - `test_request_card_without_service_refused` — a `ScenarioCard` with `expected_result="booking_request"`, `service=None` is refused.
  - `test_handoff_without_service_ok` — `expected_service=None, expected_price_paise=None, expected_result="handoff"` loads.
  - `test_reviewed_cases_only_reviewed(tmp_path)` — save one `draft` and one `reviewed`; `reviewed_cases(tmp_path)` returns only the reviewed id.
  - `test_broken_file_named(tmp_path)` — write `bad.json` with `{`; `load_cases` raises `BadCase` whose text contains `bad.json`.
  - `test_file_name_must_match_id(tmp_path)` — a valid case with id `a` saved as `b.json` raises `BadCase`.
  - `test_save_refuses_overwrite(tmp_path)` — second `save_case(..., overwrite=False)` raises `FileExistsError`; with `overwrite=True` it works.
  - `test_save_keeps_hindi_readable(tmp_path)` — a message `"नमस्ते"` appears as-is in the file text.
- [ ] **Step 3: Run; expect FAIL (`ModuleNotFoundError: evals.golden`).**
- [ ] **Step 4: Write `evals/golden.py`** (cross-field rules as one `model_validator(mode="after")` per model; a shared helper `_check_service(business, service, price)`).
- [ ] **Step 5: Run `evals/tests`; expect PASS (old runner tests too).**
- [ ] **Step 6: Commit** `feat(evals): Golden case format, checked against the seed data (Story 7.1)`.

**CHECKPOINT** — stop and explain Task 2 to the user (CORE).

---

### Task 3: The draft-and-review tool (STANDARD)

**Files:**
- Create: `evals/golden_tool.py`, `evals/prompts/draft.v1.md`, `evals/datasets/scenario_cards.json`
- Modify: `evals/README.md`
- Test: `evals/tests/test_golden_tool.py`

**Interfaces:**
- Consumes: Task 2 (`ScenarioCard`, `GoldenCase`, `save_case`, `load_case`, `BadCase`, `GOLDEN_DIR`); `app.modules.agent.ai.AIModel`, `Turn`, `AIFailed`, `AIConfigError`, `get_ai`.
- Produces (`evals/golden_tool.py`):
  - `DRAFT_PROMPT = EVALS_DIR / "prompts" / "draft.v1.md"`; `CARDS_FILE = EVALS_DIR / "datasets" / "scenario_cards.json"`; `DRAFT_TIMEOUT_SECONDS = 60.0`.
  - `draft_prompt(card: ScenarioCard) -> str` (the filled system prompt).
  - `load_cards(path: Path) -> dict[str, ScenarioCard]` (file shape `{"cards": [...]}`; duplicate ids → `BadCase`).
  - `draft_case(card: ScenarioCard, ai: AIModel) -> GoldenCase`
  - `review(case_id: str, folder: Path) -> GoldenCase` (validates, sets `status="reviewed"`, saves with `overwrite=True`).
  - `main(argv: list[str] | None = None, ai: AIModel | None = None) -> int` — subcommands `draft <card_id> [--cards PATH] [--out-dir PATH]` and `review <case_id> [--dir PATH]`. `ai=None` means `get_ai()` (tests pass a stub).

`draft_case` behavior:
- System prompt = `draft_prompt(card)`: `prompts/draft.v1.md` filled with `string.Template.substitute` (`$business_name`, `$services`, `$hours`, `$scenario`, `$behavior`, `$language`, `$expected_result`, `$service`). Not `str.format`: the prompt shows a JSON shape, and its `{ }` would crash `format`. Services are one line each: `- Tap repair: ₹199, 30 minutes` (`f"₹{price_paise // 100}"`; all seed Prices are whole rupees). `$service` is the card's Service or `none`.
- Why no `metered.py`: the draft is a builder tool, not a Customer chat. It must not spend a Business's daily cap or the production wallet, and eval traffic stays out of Langfuse (agent-architecture-v2 "Evals"). Say this in a `golden_tool.py` comment.
- One call: `ai.reply(system, [Turn("customer", "Write the conversation now.")], DRAFT_TIMEOUT_SECONDS, may_call_tools=False)`.
- The reply must be JSON `{"conversation": [{"role", "text"}...], "expected_details": {...}}`. Strip a leading ```` ```json ```` / ```` ``` ```` fence and the closing fence first. Bad JSON → `BadCase("draft: the AI did not answer with JSON")`.
- Code fills the rest: `id=card.id`, `status="draft"`, `business`, `scenario`, `language`, `expected_result` from the card; `expected_service=card.service`; `expected_price_paise` = the seed Price of `card.service`, or `None`. Then `GoldenCase.model_validate(...)` (a bad LLM shape → `BadCase` with the reason).

`draft.v1.md` must tell the model: the roles are exactly `"customer"` and `"agent"` (no other role names, no other keys); write a realistic chat between a Customer and the Business's booking assistant; at most 8 messages; the Customer writes first; Hindi in Devanagari, Hinglish in Latin letters; use only fake details (a made-up Indian name, a phone starting `98765`, a made-up address); the assistant never states a Price or a time that is not in the facts; answer ONLY with the JSON shape above; `expected_details` holds exactly what the Customer said (null if never said).

`main` prints one line per outcome, e.g. `drafted evals/datasets/golden/<id>.json (status draft) — read it, fix it, then run: review <id>`, and `reviewed <id>`. Errors print `ERROR: <reason>` and return 2: `BadCase`, `FileExistsError` (`"<file> exists: delete it first to draft again"`), `AIFailed` (`"the AI failed: <reason>"`), `AIConfigError`, unknown card id. `get_ai()` reads settings, which raise a pydantic `ValidationError` when `DATABASE_URL`/`REDIS_URL` are missing: catch it around `get_ai()` only and print `ERROR: AI settings are missing: set AI_PROVIDER, AI_MODEL, the provider key, DATABASE_URL and REDIS_URL` (never print the env values). Before `draft`, check the target file does not exist, so a second draft never spends an AI call.

- [ ] **Step 1: Write the failing tests `evals/tests/test_golden_tool.py`.** A `StubAI` class with `model_id = "stub"`, `max_output_tokens = 0`, a fixed `text`, and `reply(...)` that records its call and returns `AIReply(self.text, 0, 0)` (raise `AIFailed("timeout")` when `text is None`). A cards file in `tmp_path` with one `team` / `Tap repair` / `booking_request` card `tap-en-happy`.
  - `test_draft_writes_draft_case(tmp_path)` — `main(["draft", "tap-en-happy", "--cards", ..., "--out-dir", ...], ai=stub)` returns 0; the file loads with `status == "draft"`, `expected_price_paise == 19900`, `expected_service == "Tap repair"`.
  - `test_draft_price_comes_from_seed_not_ai(tmp_path)` — the stub's JSON also has `"expected_price_paise": 1` at top level. The parser keeps only `conversation` and `expected_details` from the AI JSON, so the run returns 0 and the saved price is 19900.
  - `test_draft_prompt_has_facts(tmp_path)` — the system prompt the stub got contains `"Tap repair"`, `"₹199"` and the card's `behavior` text.
  - `test_draft_strips_code_fences(tmp_path)` — stub text wrapped in ```` ```json … ``` ````; returns 0.
  - `test_draft_bad_json_writes_nothing(tmp_path)` — stub text `"Sure! Here it is"`; returns 2; no file in out-dir.
  - `test_draft_ai_failure_writes_nothing(tmp_path)` — stub raises `AIFailed`; returns 2; no file.
  - `test_draft_never_overwrites(tmp_path)` — draft once; edit the file; draft again returns 2, the stub got exactly 1 call, and the edit is still there.
  - `test_unknown_card(tmp_path)` — returns 2.
  - `test_review_marks_reviewed(tmp_path)` — after a draft, `main(["review", "tap-en-happy", "--dir", ...])` returns 0 and the file now has `status == "reviewed"`.
  - `test_review_refuses_bad_case_and_keeps_file(tmp_path)` — set the price in the file to 20000; review returns 2; the file text is byte-for-byte unchanged.
- [ ] **Step 2: Run; expect FAIL (`ModuleNotFoundError: evals.golden_tool`).**
- [ ] **Step 3: Write `prompts/draft.v1.md`, `golden_tool.py`, and `datasets/scenario_cards.json`** with 2 real cards: `solo-ac-service-en-happy` (solo, happy_path, `AC service`, en, booking_request) and `team-tap-hinglish-person` (team, asks_for_person, no service, hinglish, handoff).
- [ ] **Step 4: Run `evals/tests`; expect PASS. Run coverage:** `uv run --project backend pytest evals/tests --cov --cov-config=evals/.coveragerc`; expect >= 80 %.
- [ ] **Step 5: Add tests for the real repo files** — `test_repo_cards_load`: `load_cards(CARDS_FILE)` returns both ids; `test_repo_prompt_renders`: for each real card, `draft_prompt(card)` has no `$` placeholder left and contains the Business name. Run; PASS.
- [ ] **Step 6: README.** Add a "Golden Dataset" section: what a Scenario Card and a case are; the commands (`uv run --project backend python -m evals.golden_tool draft <card id>`, then fix the file by hand, then `... review <case id>`); the AI env vars it needs (`AI_PROVIDER`, `AI_MODEL`, the provider key, and `DATABASE_URL`/`REDIS_URL` because settings need them; Groq also needs `APP_ENV=local`; settings never read `.env` by themselves); "only `reviewed` cases are used by the runner"; "fake data only". Add the new files to the Files table.
- [ ] **Step 7: Lint** from the repo root: `uv run --project backend ruff check evals` and `uv run --project backend ruff format --check .`; green.
- [ ] **Step 8: Commit** `feat(evals): draft-and-review tool for Golden cases (Story 7.1)`.

---

### Task 4: Finish

- [ ] **Step 1:** Full backend suite (WSL): `uv run pytest -q`, `uv run ruff check .`, `uv run lint-imports`; from the root `uv run --project backend ruff format --check .`; all green. Do not commit the stray root file `t --state merged --search "6.6`.
- [ ] **Step 2:** Manual smoke (ask the user first; it costs a few cents): run `draft solo-ac-service-en-happy` with the real AI env; read the file together; do NOT commit the output (Story 7.3 makes the real cases). Delete the file after.
- [ ] **Step 3:** Set `7-1-golden-dataset-format-and-draft-and-review-tool: done` and `epic-7: in-progress` in `_bmad-output/implementation-artifacts/sprint-status.yaml` (on this branch).
- [ ] **Step 4:** Commit; then the Opus whole-branch review, the mattpocock code review, and the PR (closes #36).

## Note for Story 7.2

`evals/runner.py` still runs the placeholder dataset. Story 7.2 switches it to `reviewed_cases()` and the real agent loop, seeding with `seed_business` on a Testcontainers database. This story only provides the format, the tool, and the `reviewed` filter. The AC "when the eval fixture loads" is proved here by the backend integration test `test_demo_seed.py`; the evals-side fixture comes in 7.2. Say this in the PR.
