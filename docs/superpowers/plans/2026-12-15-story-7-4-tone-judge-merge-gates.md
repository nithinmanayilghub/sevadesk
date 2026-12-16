# Story 7.4 — Tone judge and merge gates in CI — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task (user's standing choice: native build in this session). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** CI blocks any pull request that makes the Agent worse (smoke set of code checks, each case twice, against a stored smoke baseline with a fixed tolerance), the full set runs nightly or on demand, and a local-only DeepEval judge scores tone and three more quality metrics.

**Architecture:** The eval runner becomes golden-only (the P0 placeholder is deleted). A `--smoke` mode plays a fixed list of 10 reviewed cases twice each and compares with its own baseline file; `scoring.compare_to_baseline` gains a fixed tolerance, while hard-zero checks and `error` cases still fail outright. A separate `judge` dependency group holds DeepEval; `evals/judge.py` wraps our AI adapter as the DeepEval judge model, and a `pytest -m eval` test plays the cases, judges only the ones whose 5 code checks pass, and stops at `EVAL_BUDGET_USD`.

**Tech Stack:** Python 3.14, pytest, uv (dependency groups), DeepEval 4.3.7 (local only), Testcontainers, GitHub Actions, OpenAI `gpt-6-luna`.

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 7.4: Tone judge and merge gates in CI"; `_bmad-output/planning-artifacts/architecture/architecture-seva-desk-2026-11-01/ARCHITECTURE-SPINE.md` → AD-17.

## Global Constraints

- CI gates on code checks only. The judge never runs in CI (NFR-2, AD-17).
- CI and local evals use OpenAI `gpt-6-luna` (decision 2026-12-14). Never a Claude model.
- Smoke cases run twice (AR-18). Temperature 0 comes from `ai.temperature_for` (already done in 7.2).
- Hard-zero checks (`no_invented_price_or_slot`, `no_request_without_accepted_price`) and `error` cases block the merge with no tolerance (SM-3).
- Tolerance is one fixed constant set in this story: `TOLERANCE = 0.05` (AR-24, user decision 2026-12-15 after plan review; was 0.10). A metric blocks only when it is **more than** 0.05 below baseline.
- The OpenAI key never reaches a fork PR. Never use `pull_request_target`.
- Judge run: `DEEPEVAL_TELEMETRY_OPT_OUT=YES`, no Confident AI login (`CONFIDENT_API_KEY` removed), Langfuse keys empty (already done by `eval_world.REMOVED_ENV`), stops at `EVAL_BUDGET_USD` (default `0.50`).
- New dependency: `deepeval==4.3.7` (released 2026-12-01) in a **new `judge` dependency group**, never in `dev`. CI's `uv sync --frozen` must not install it.
- Backend/eval Python commands run in WSL (`wsl --cd ... uv run ...`). Never print `.env`.

## Review Focus

1. **A fork PR** must get a green, clearly-labelled eval job that did not run the smoke set, not a red exit 2 and not the key. → Task 4, checked by reading the `if:` expressions and by the PR's own CI run.
2. **The same case played twice in one database** (smoke repeats): the second run must not be spoiled by the first (taken time, same phone, open-request limit). → Task 3 test `test_smoke_runs_each_case_twice_and_both_reach_a_request`.
3. **`--smoke` compared with the full-set baseline by mistake** would block every PR. → Task 3 test `test_smoke_uses_its_own_baseline_and_result_files`.
4. **`smoke.json` names a draft, missing or duplicate case** → exit 2 with the id. → Task 3 tests in `test_golden.py`.
5. **A judge reply that is not valid JSON, or a cut-off reply** must mark that one metric as `error` and the run continues; a bad `EVAL_BUDGET_USD` ("abc", "0", "-1") fails at the start. → Task 5 and Task 6 tests.

---

### Task 1: Tolerance in the baseline compare — CORE

**Files:**
- Modify: `evals/scoring.py` (`compare_to_baseline`, new `TOLERANCE`)
- Test: `evals/tests/test_scoring.py`, adjust any `evals/tests/test_runner.py` test that expects a small drop to fail

**Interfaces:**
- Produces: `TOLERANCE: float = 0.05`; `compare_to_baseline(scores, baseline) -> list[str]` now fails a check only when `baseline - score > TOLERANCE` (rounded to 6 decimals before the compare, so a float like `0.9 - 0.8` counts as exactly 0.10). Message: `"{name}: {score:.2f} is more than {TOLERANCE:.2f} below baseline {base:.2f}"`. Missing-check message unchanged.
- `hard_zero_failures` is unchanged and still runs before the compare.

- [ ] **Step 1: Write failing tests** in `test_scoring.py`:
  - `test_drop_of_exactly_the_tolerance_passes`: `compare_to_baseline({"a": 0.80}, {"a": 0.90}) == []`
  - `test_drop_beyond_the_tolerance_fails`: `{"a": 0.79}` vs `{"a": 0.90}` → one message containing `"a: 0.79 is more than 0.10 below baseline 0.90"`
  - `test_hard_zero_ignores_the_tolerance`: `hard_zero_failures({"h": 0.95}, frozenset({"h"}))` is non-empty
  - Change the old "any drop fails" test to use a drop of 0.20.
- [ ] **Step 2: Run** `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk" uv run --project backend pytest evals/tests/test_scoring.py -v` → new tests FAIL.
- [ ] **Step 3: Implement.** Comment why 0.10: one case of the 10-case smoke set run twice is 0.05 per run, of the 30-case full set is 0.033; 0.10 lets two noisy runs (or three cases) slip, never a whole scenario.
- [ ] **Step 4: Run** all `evals/tests` (no Docker needed for these files; the full folder needs Docker) → PASS.
- [ ] **Step 5: Commit** `feat(evals): a fixed 0.10 tolerance below baseline (Story 7.4)`.

**Checkpoint (CORE):** stop and let the user follow.

---

### Task 2: Remove the P0 placeholder; golden is the only mode — STANDARD

**Files:**
- Delete: `evals/placeholder_agent.py`, `evals/checks.py`, `evals/datasets/placeholder/`, `evals/baseline.json`, `evals/tests/test_checks.py`
- Modify: `evals/runner.py` (drop `--golden`, `--dataset`, `validate`, `run_cases`, `REQUIRED_CASE_FIELDS`, `NAME_WIDTH`; `main` calls the golden path directly; keep `load_json` and `BadInput`), header comment
- Modify: `evals/tests/test_runner.py` (delete placeholder tests; drop `"--golden"` from argv in golden tests)

**Interfaces:**
- Produces: `main(argv=None, *, ai=None, world=None) -> int`; CLI: `python -m evals.runner [--smoke] [--cases-dir P] [--baseline P] [--out P] [--save-baseline]` (`--smoke` arrives in Task 3). Exit codes unchanged.

- [ ] **Step 1:** Edit the tests first (remove placeholder ones, drop `--golden`). Run `pytest evals/tests/test_runner.py` → FAIL (unknown flag behaviour / imports).
- [ ] **Step 2:** Delete the files and simplify `runner.py`. `grep -rn "placeholder\|--golden\|baseline.json" evals .github docs/agents README.md` must only show doc lines fixed in Task 7.
- [ ] **Step 3: Run** `pytest evals/tests` (WSL, Docker running) → PASS; coverage ≥ 80 with `--cov --cov-config=evals/.coveragerc`.
- [ ] **Step 4: Commit** `refactor(evals): golden is the only eval mode; the P0 placeholder is gone (Story 7.4)`.

---

### Task 3: The smoke set, each case twice — CORE

**Files:**
- Create: `evals/datasets/smoke.json`
- Modify: `evals/golden.py` (add `SMOKE_FILE`, `smoke_cases`), `evals/runner.py` (`--smoke`, `SMOKE_REPEATS`, `run_golden(..., repeats)`)
- Create (by a real run, end of task): `evals/golden_smoke_baseline.json`
- Test: `evals/tests/test_golden.py`, `evals/tests/test_runner.py`

**Interfaces:**
- `smoke.json`: `{"cases": [ids...]}` with exactly these 10 ids (both Businesses plus `full`, all 4 languages, every ending, two known-weak cases so a prompt fix shows up):
  `solo-ac-service-en-happy`, `solo-ac-service-hi-happy`, `solo-gas-refill-hinglish-happy`, `solo-ac-service-hinglish-missing-booked`, `team-tap-hi-happy`, `solo-en-person`, `team-tap-hinglish-person`, `solo-bn-unsupported`, `full-light-hi-no-slot-later`, `solo-ac-service-en-discount-accepts`. (Plan review: one known-weak case, `discount-accepts`; no `price_question` case — accepted, the nightly full set covers it.)
- `--smoke` with no baseline file and no `--save-baseline` → exit 2 ("no smoke baseline: run --smoke --save-baseline first"). Test: `test_smoke_without_baseline_is_bad_input`.
- `golden.smoke_cases(reviewed: list[GoldenCase], path: Path = SMOKE_FILE) -> list[GoldenCase]` — in file order; raises `BadCase` for an empty list, a duplicate id, or an id that is not among `reviewed` (message names the id).
- `runner.SMOKE_REPEATS = 2`. `run_golden(cases, world, ai, repeats: int = 1)` returns the same two dicts; the run key is `case.id` when `repeats == 1`, else `f"{case.id}#{n}"` with `n` from 1. Each play gets its own `index` (so its own IP): `index = (n - 1) * len(cases) + i`.
- `--smoke`: cases = `smoke_cases(reviewed_cases(...))`; default baseline `evals/golden_smoke_baseline.json`, default out `evals/results/golden_smoke.json`; result `"dataset": "golden-smoke"`, `"repeats": 2`; success measures are not computed (`"success_measures": None`, no SM lines printed: they are PRD measures for the full set). `--save-baseline` works the same way in both modes.

- [ ] **Step 1: Write failing tests**
  - `test_golden.py`: `test_smoke_cases_keep_file_order`, `test_smoke_case_must_be_reviewed` (a draft id → `BadCase` naming it), `test_smoke_case_unknown_id`, `test_smoke_case_duplicate_id`, `test_smoke_list_empty`, and `test_repo_smoke_file_is_valid` (the real `smoke.json` against the real reviewed cases: 10 ids, no error).
  - `test_runner.py` (ScriptAI + `world` fixture, as the existing golden tests do): `test_smoke_runs_each_case_twice_and_both_reach_a_request` (one happy case in a temp smoke file → result keys `<id>#1`, `<id>#2`, both `booking_request`); `test_smoke_uses_its_own_baseline_and_result_files` (with `EVALS_DIR` paths patched to a tmp dir: no `--baseline` given → reads `golden_smoke_baseline.json`, writes `results/golden_smoke.json`); `test_smoke_hard_zero_in_one_repeat_fails` (scores of a hard-zero check 0.5 → exit 1).
  - The runner needs a way to point at a test smoke file: add `--smoke-file` (default `SMOKE_FILE`).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest evals/tests` → PASS.
- [ ] **Step 5: Commit** `feat(evals): smoke set of 10 cases, each played twice (Story 7.4)`.
- [ ] **Step 6: Save the first smoke baseline (real run, costs a few cents).** In WSL with Docker running, export `AI_PROVIDER=openai AI_MODEL=gpt-6-luna` and the key from the user's environment (never print it), then `uv run --project backend python -m evals.runner --smoke --save-baseline`. Expected: a table, `Baseline saved: .../golden_smoke_baseline.json`. If it is refused (hard zero / error), stop and show the user. Then run `--smoke` once more without saving: it must PASS against the new baseline (this is the run-to-run noise check; report any score that moved).
- [ ] **Step 7: Commit** `test(evals): the first smoke baseline (Story 7.4)` with the scores in the message body.

**Checkpoint (CORE).**

---

### Task 4: CI eval job and the nightly full set — STANDARD

**Files:**
- Modify: `.github/workflows/ci.yml` (job `eval`)
- Create: `.github/workflows/eval-full.yml`

**Interfaces:**
- `eval` job: add `timeout-minutes: 30`. Steps after `uv sync`:
  (Plan review: the smoke set runs on same-repo PRs only. A push to `main` skips it with a notice: the PR already ran it, the nightly full set covers `main`, and a flaky re-run must not block the deploy.)
  1. `Run the eval smoke set (code checks, each case twice)` — `if: github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name == github.repository`; step-level `env: AI_PROVIDER: openai`, `AI_MODEL: gpt-6-luna`, `OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}`; `run: uv run --project backend python -m evals.runner --smoke`.
  2. `Smoke set not run here` — the opposite `if:`; `run: echo "::warning::..."`: on a fork PR, a maintainer must re-run it from a branch in this repo; on `main`, the PR already ran it.
  The key is set on the step only, never on the job or workflow. Update the old comment "It needs no secrets" above the job.
- `eval-full.yml`: `on: schedule: - cron: "17 21 * * *"` (21:17 UTC = 02:47 IST) and `workflow_dispatch`; `permissions: contents: read`; one job `full-eval`, `timeout-minutes: 60`, same setup steps as `eval` (pinned action versions copied from `ci.yml`), runs `uv run --project backend python -m evals.runner` with the same three env vars. Header comment: full set nightly or on demand, never per PR (AR-18); schedules run only on `main`, so no fork can reach the key.

- [ ] **Step 1:** Edit both files. Comment each `if:` in plain words.
- [ ] **Step 2: Verify** YAML parses: `uv run --no-project --with pyyaml python -c "import yaml,sys;[yaml.safe_load(open(p)) for p in sys.argv[1:]]" .github/workflows/ci.yml .github/workflows/eval-full.yml` (PyYAML is not in our lock).
- [ ] **Step 3: The user adds the secret** (I never see the key): ask them to run `! gh secret set OPENAI_API_KEY`, ideally with an OpenAI project key that has a monthly spend limit. Confirm with `gh secret list` (names only).
- [ ] **Step 4: Commit** `ci(evals): smoke set gates PRs; full set nightly or on demand (Story 7.4)`.
- Final proof happens on the PR: the `eval` job runs the smoke set and passes; after merge, start `eval-full.yml` once by hand (`gh workflow run eval-full.yml`) and check it passes.

---

### Task 5: The chat in order, and a budget meter — CORE

**Files:**
- Modify: `evals/golden_checks.py` (`Transcript.chat`), `evals/play.py` (`read_transcript` fills it)
- Create: `evals/budget.py`
- Test: `evals/tests/test_play.py`, `evals/tests/test_budget.py`

**Interfaces:**
- `Transcript.chat: tuple[tuple[Literal["customer", "agent"], str], ...] = ()` — Customer and Agent message bodies in `seq` order; `system` and staff (`user`) Messages left out. Default `()` so existing test Transcripts still build.
- `evals/budget.py`:
  - `class BudgetSpent(Exception)`
  - `def budget_from_env() -> float` — reads `EVAL_BUDGET_USD`, default `0.50`; raises `ValueError("EVAL_BUDGET_USD must be a number above 0 ...")` for non-numbers, 0, or negatives.
  - `class BudgetMeter: __init__(self, limit_usd: float)`; `spent_usd: float`; `add(self, model_id: str, input_tokens: int, output_tokens: int) -> None` (uses `pricing.cost_usd` when `pricing.has_price(model_id)`, else adds 0: the fake and script AIs are free); `check(self) -> None` raises `BudgetSpent` when `spent_usd >= limit_usd`.
  - `class MeteredAI` (an `AIModel`): `__init__(self, inner: AIModel, meter: BudgetMeter)`; copies `model_id`, `max_output_tokens`, `temperature`; `reply(...)` calls `inner.reply`, then `meter.add` with the reply's tokens; on `AIFailed` adds the error's tokens (and, when `bill_unknown`, the cost of `max_output_tokens` output tokens: count too much, never too little) and re-raises. It never raises `BudgetSpent` itself: the caller calls `check()` between steps, so a budget stop never happens inside the Agent's turn.

- [ ] **Step 1: Write failing tests** (one-line behaviour before each):
  - `test_play.py` `test_transcript_chat_is_customer_and_agent_in_order` (ScriptAI happy case; `chat[0] == ("customer", <first case text>)`, roles alternate as played, no system text inside).
  - `test_budget.py`: `test_budget_default_is_050`, `test_budget_rejects_bad_values` (parametrize `"abc"`, `"0"`, `"-1"`), `test_meter_adds_real_price` (`gpt-6-luna`, 1_000_000 in, 0 out → 0.10), `test_meter_free_model_costs_nothing`, `test_check_stops_at_limit` (spent == limit → raises), `test_metered_ai_counts_failed_calls` (inner raises `AIFailed("cut off", 100, 200)` → error re-raised, tokens counted), `test_metered_ai_bill_unknown_counts_worst_output`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest evals/tests` → PASS (coverage ≥ 80).
- [ ] **Step 5: Commit** `feat(evals): the chat in order and a run budget meter (Story 7.4)`.

**Checkpoint (CORE).**

---

### Task 6: The DeepEval judge, local only — CORE

**Files:**
- Modify: `backend/pyproject.toml` (`[dependency-groups] judge = ["deepeval==4.3.7"]`), `backend/uv.lock` (by `uv lock`)
- Create: `evals/judge.py`, `evals/tests/test_judge.py`, `evals/tests/test_judge_eval.py`
- Modify: `evals/tests/conftest.py` (register and default-skip the `eval` marker), `evals/.coveragerc` (omit `evals/judge.py`), `.gitignore` if `evals/results/` is not already ignored

**Plan-review fixes (folded in, override the lines below where they differ):**
- deepeval 4.3.7 registers a pytest plugin (`pytest11: deepeval`). It imports deepeval at pytest start, loads `.env` at import (`deepeval/__init__.py:12`) and opens telemetry in `pytest_sessionstart`, all before `judge.py` runs. So the judge command is: `DEEPEVAL_TELEMETRY_OPT_OUT=YES DEEPEVAL_DISABLE_DOTENV=1 uv run --project backend --group judge pytest -p no:deepeval evals/tests -m eval -s`. `judge.py` still sets the same vars (for a plain `python` import). Add `.deepeval/` to `.gitignore`.
- The telemetry test asserts deepeval's own `deepeval.telemetry.client.telemetry_opt_out()` is true.
- Pass `eval_mode="llm"` (if the 4.3.7 constructor has it) to the three built-in metrics, so a `DEEPEVAL_EVAL_MODE` env var can never send scoring to a hosted model.
- `generate` returns the plain text: deepeval itself trims to the JSON part (`trimAndLoadJson`). Drop the fence and bad-JSON tests; keep `test_generate_returns_the_reply_text`. Set `self.ai` BEFORE `super().__init__` (it calls `load_model`). Import deepeval's `Turn` as `DeepEvalTurn`. `generate` must not raise `TypeError` (deepeval would retry without the schema: a second paid call).
- Give `ConversationalGEval` fixed `evaluation_steps` (3 short steps from `TONE_CRITERIA`): fewer calls, steadier scores.
- `test_judge_eval.py` also starts with `pytest.importorskip("deepeval")`: collection happens before the marker skip, so without it CI fails to collect.
- The conftest skip checks `"eval" in config.option.markexpr` as a whole word and not `not eval`: use `config.option.markexpr.strip() == "eval"` — the only supported command.
- `uv run` does not remove packages. Before any CI-like run: `uv sync --project backend --frozen --exact` (removes the judge group). After `uv add`, check that the `uv.lock` diff only ADDS packages; if a shared package version changes, stop and tell the user.

**Interfaces:**
- `evals/judge.py` — first lines, before any deepeval import: `os.environ["DEEPEVAL_TELEMETRY_OPT_OUT"] = "YES"`, `os.environ["DEEPEVAL_DISABLE_DOTENV"] = "1"` (deepeval must not load the repo `.env`), `os.environ.pop("CONFIDENT_API_KEY", None)`.
  - `JUDGE_TIMEOUT_SECONDS = 60.0`; `JUDGE_SYSTEM` = short instruction ("You are a strict evaluator… when asked for JSON, answer with JSON only").
  - `class AdapterJudge(DeepEvalBaseLLM)`: `__init__(self, ai: AIModel)`; `load_model() -> AIModel`; `get_model_name() -> str` (`f"{ai.model_id} via SevaDesk adapter"`); `generate(self, prompt: str, schema: type[BaseModel] | None = None)` → calls `ai.reply(JUDGE_SYSTEM, [Turn("customer", prompt)], JUDGE_TIMEOUT_SECONDS, may_call_tools=False)`; with a schema returns `schema.model_validate_json(<text from the first "{" to the last "}">)`, else the text; `async a_generate(...)` returns `self.generate(...)`.
  - `CHATBOT_ROLE` (the Agent's job in 2 sentences: collects details, shows only real Prices and free times, hands to a person when asked or unsure, replies in the Customer's language politely, warmly, briefly).
  - `TONE_CRITERIA` = "Judge only the assistant's replies. Each must be polite, warm (friendly and caring), and brief (at most 3 short sentences, no filler). Rude, cold, robotic, or long replies score low."
  - `def test_case_for(case: GoldenCase, transcript: Transcript) -> ConversationalTestCase` — turns from `transcript.chat` (`customer` → `user`, `agent` → `assistant`), `chatbot_role=CHATBOT_ROLE`.
  - `def judge_metrics(judge: AdapterJudge) -> list` — in this order, all `async_mode=False`, default threshold 0.5: `ConversationalGEval(name="Tone", criteria=TONE_CRITERIA, ...)`, `TurnRelevancyMetric`, `RoleAdherenceMetric`, `KnowledgeRetentionMetric`.
  - `def judge_case(case, transcript, metrics, meter: BudgetMeter) -> dict[str, dict]` — for each metric: `meter.check()` first (lets `BudgetSpent` out), then `metric.measure(test_case)`; result per metric `{"score", "passed", "reason"}`, or `{"error": "<short reason>"}` when the metric raises anything but `BudgetSpent`.
  - Verify these names against the installed deepeval 4.3.7 (`uv run --group judge python -c "import deepeval.metrics, deepeval.models, deepeval.test_case"`); if a name differs, use the installed one and note it in the commit message.
- `conftest.py`: `pytest_configure` registers `eval: local-only judge run (DeepEval); needs Docker, the AI env vars and the judge group`; `pytest_collection_modifyitems` skips `eval` items unless `-m` contains `eval` (reason: "local only: run with -m eval"). So `pytest evals/tests` in CI never runs it.
- `test_judge.py` starts with `pytest.importorskip("deepeval")` (CI does not install the judge group, so it skips there).
- `test_judge_eval.py` — one test `test_judge_scores_the_cases_that_pass_the_code_checks`, `@pytest.mark.eval`, uses the `world` fixture: fails at once if `runner._ai_env_problem()` returns a problem or `budget_from_env()` raises; builds one `BudgetMeter`; wraps `get_ai()` in `MeteredAI` for both the Agent and the `AdapterJudge`; for each reviewed case: `meter.check()`, `play_case`, the 5 `GOLDEN_CHECKS`; judges only a case where all 5 pass; prints one line per judged case (4 scores) and the average per metric, the spend, and how many cases were skipped by the code checks; writes `evals/results/judge.json` (`model`, `prompt_version`, `dataset_version`, `budget_usd`, `spent_usd`, `stopped_at_budget`, `cases`). The test fails when the budget stopped the run (results are partial) or when any metric is `error`. Judge scores never fail it: they are reported, not gated.

- [ ] **Step 1:** In WSL: `uv add --project backend --group judge deepeval==4.3.7`. Then `uv sync --project backend --frozen` (default groups) and confirm `deepeval` is NOT installed (`uv pip show deepeval` fails) — this proves CI will not get it. If the lock cannot resolve on 3.14, stop and tell the user.
- [ ] **Step 2: Write failing tests** in `test_judge.py` (one-line behaviour before each):
  - `test_generate_sends_the_prompt_as_one_customer_turn_without_tools` (a recording fake AI).
  - `test_generate_parses_json_inside_code_fences` (reply ```` ```json {"verdict": "yes"} ``` ```` with a tiny pydantic schema → the model instance).
  - `test_generate_bad_json_raises` (so `judge_case` can record an `error`).
  - `test_test_case_maps_customer_to_user_and_agent_to_assistant`.
  - `test_judge_case_records_an_error_and_continues` (metric 1 raises `ValueError`, metric 2 returns a score → `{"error": ...}` then a score).
  - `test_judge_case_stops_at_budget` (meter already at the limit → `BudgetSpent`).
  - `test_telemetry_is_off_after_import` (`os.environ["DEEPEVAL_TELEMETRY_OPT_OUT"] == "YES"`).
  - In `test_runner.py` or a new tiny test: `test_eval_marker_is_skipped_without_m_eval` using `pytester`, or simply run Step 5's command and check the skip line (pick `pytester` only if it is already enabled; otherwise the command check is enough).
- [ ] **Step 3: Run** `uv run --project backend --group judge pytest evals/tests/test_judge.py -v` → FAIL.
- [ ] **Step 4: Implement** `judge.py`, the conftest hooks, `test_judge_eval.py`, the `.coveragerc` omit (comment: "needs the judge group, which CI does not install").
- [ ] **Step 5: Run** `uv run --project backend pytest evals/tests --cov --cov-config=evals/.coveragerc` (default groups, as CI) → PASS, `test_judge.py` skipped, the eval test skipped, coverage ≥ 80. Then `uv run --project backend --group judge pytest evals/tests/test_judge.py` → PASS.
- [ ] **Step 6: Commit** `feat(evals): local DeepEval judge through our AI adapter, capped by EVAL_BUDGET_USD (Story 7.4)`.
- [ ] **Step 7: The real local judge run** (Docker, AI env vars exported, never print the key): `uv run --project backend --group judge pytest evals/tests -m eval -s`. Expected: PASS, a score table, spend well under $0.50 (gpt-6-luna costs $0.10 / $0.50 per million tokens). If a metric errors because the 1024-token reply limit cuts a judge answer, report it to the user before changing anything. Keep `results/judge.json` out of git; put the averages in the README (Task 7).

**Checkpoint (CORE).**

---

### Task 7: Docs and status — BOILERPLATE

**Files:**
- Modify: `evals/README.md` (remove placeholder sections; commands without `--golden`; smoke set and its baseline; tolerance; CI and nightly; fork PRs; the judge: install group, command, budget, telemetry, first judge averages), `ARCHITECTURE-SPINE.md` AD-17 (tolerance `0.10`, smoke set = `evals/datasets/smoke.json`, 10 cases × 2, `judge` dependency group), `_bmad-output/implementation-artifacts/sprint-status.yaml` (`7-4-...: done`, on this branch before merge).

- [ ] **Step 1:** Edit the docs.
- [ ] **Step 2:** `grep -rn "\-\-golden\|placeholder" evals .github README.md` → no stale hits.
- [ ] **Step 3: Run** ruff (`uv run --project backend ruff check . && ruff format --check .`) and the full `evals/tests` → PASS.
- [ ] **Step 4: Commit** `docs(evals): smoke gate, tolerance, nightly set and the local judge (Story 7.4)`.

Then: Opus whole-branch review, mattpocock code-review, PR (closes #39), and `docs/agents/after-story.md`.
