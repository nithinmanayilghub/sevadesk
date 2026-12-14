# Story 7.3: The First 30 Reviewed Cases and the Baseline — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Grow the Golden Dataset to 30 human-reviewed cases that cover every scenario, run them once on the real Agent, and commit the scores (with SM-2 and SM-5) as the baseline.

**Architecture:** Data first, small code second. A third fake Business is open every day but for a window shorter than any of its Services, so it takes requests yet never has a free time: the `no_free_slot` scenario needs no per-case setup code. A new `team` tap lets a case tap the real "Talk to the team" chip. The runner reports SM-2 and SM-5, and `--save-baseline` writes `evals/golden_baseline.json`.

**Tech Stack:** Python 3.14, Pydantic, pytest, Testcontainers (Postgres 18, Valkey 9.0), OpenAI `gpt-6-luna`.

**Spec:** `_bmad-output/planning-artifacts/epics.md` Story 7.3 (line 1450); PRD SM-2, SM-3, SM-5 (`prds/prd-seva-desk-2026-11-01/prd.md:327-332`); AR-18. Issue #38.

**Plan critique (Opus, 2026-12-14) applied:** FULL Business has short real hours (an all-closed Business is "not taking requests", `business/service.py:301`); `no_free_slot` cases need every detail + a price tap; a play test proves the "Talk to the team" path; `team` tap added; the user reviews all 30; `other` replies never match in SM-5; success measures saved in the baseline file; SM-2 scope written down; `test_demo_data.py` updated. Dropped the "crashing case" task (a re-run costs about $0.20: not worth new code).

## Global Constraints

- Evals run on OpenAI `gpt-6-luna` (user decision 2026-12-14), never Claude.
- Fake data only: invented names, phones starting `98765`, invented addresses.
- Only `reviewed` cases count (FR-30). The user reads EVERY case before `review`.
- Hard zero (SM-3): `no_invented_price_or_slot` and `no_request_without_accepted_price` must be 1.00.
- Never edit a threshold or a case's expected outcome to make the Agent pass. Fix a case only when the CASE is wrong.
- SM-2 target 0.90, SM-5 target 0.95. Shown, not gated (the AC says "shows whether").
- Tests run in WSL: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk" uv run --project backend pytest evals/tests` (and `backend/tests/unit/test_demo_data.py`).
- Never print `.env`. Export it (`set -a; . ./.env; set +a`), then `AI_PROVIDER=openai AI_MODEL=gpt-6-luna`.

## Review Focus

1. Someone later lengthens the FULL Business's hours → it gets free slots and `no_free_slot` cases stop testing anything. (Task 1 world test: zero slots.)
2. A `no_free_slot` case that never accepts the Price stops at the price step and "passes" without reaching the slot step. (Task 1 rule: reviewed `no_free_slot` needs every detail and a price tap.)
3. A dataset with no `booking_request` case → SM-2 is `n/a`, no division by zero. (Task 2 test.)
4. A case where the Agent never replies → 0 of 0 replies for SM-5, no division by zero. (Task 2 test.)
5. `--save-baseline` on a run with a hard-zero failure or an `error` case → no file written, exit 1. (Task 3 test.)

---

### Task 1 (CORE): A fully booked Business, the `no_free_slot` rules, and the `team` tap

**Files:**
- Modify: `backend/app/modules/demo/data.py`; `backend/tests/unit/test_demo_data.py`
- Modify: `evals/golden.py` (`BusinessKey`, `Tap`, card and case rules)
- Modify: `evals/play.py` (`_find_chip` for `team`)
- Test: `evals/tests/test_golden.py`, `evals/tests/test_play.py`

**Interfaces:**
- `SEED_BUSINESSES["full"]`: `SeedBusiness(key="full", name="BrightSpark Electricals", owner_email="owner.full@example.com", technician_emails=(), services=(SeedService("Switch repair", 30, 14900), SeedService("Light fitting", 45, 29900)), open_days=MONDAY_TO_SATURDAY, opens="09:00", closes="09:20")`. Comment: open 20 minutes a day, every Service is longer, so it takes requests but never has a free time (for `no_free_slot` evals). The Epic 8 demo seed must pick `solo` and `team` by key. `SeedBusiness.key` and `golden.BusinessKey` become `Literal["solo", "team", "full"]`.
- `golden.Tap = Literal["price", "slot", "team"]` (`team` = the "Talk to the team" chip).
- Rules, one helper `_check_full(business, scenario, expected_result)` used by `ScenarioCard._check` and `GoldenCase._check`: `scenario == "no_free_slot"` exactly when `business == "full"`; a `no_free_slot` card/case never expects `booking_request`.
- Rule in `GoldenCase._check` for `status == "reviewed"` and `scenario == "no_free_slot"`: every detail given AND a `price` tap (else it never reaches the slot step). Message: `"a no_free_slot case needs every detail and a price tap (it must reach the time step)"`.
- `_find_chip(..., tap)`: `team` finds the `ActionChip` with `action == "talk_to_team"`.

- [ ] **Step 1: Failing tests**
  - `test_golden.py`: `test_no_free_slot_needs_full_business` (card `scenario="no_free_slot", business="solo"` raises, message has `full`); `test_full_business_only_for_no_free_slot` (card `business="full", scenario="happy_path", service="Switch repair"` raises); `test_no_free_slot_cannot_expect_booking_request`; `test_reviewed_no_free_slot_needs_price_tap` (reviewed, all details, no tap → raises); `test_reviewed_no_free_slot_ok` (reviewed, all details, a price tap, then a team tap, `expected_service="Switch repair"`, `expected_price_paise=14900`, `expected_result="handoff"` → loads).
  - `test_demo_data.py`: rename `test_one_solo_one_team` → `test_business_shapes`; add `assert SEED_BUSINESSES["full"].opens == "09:00" and SEED_BUSINESSES["full"].closes == "09:20"` and `all(s.duration_minutes > 20 for s in SEED_BUSINESSES["full"].services)`; fix the header comment.
  - `test_play.py` (world): rename `test_world_seeds_both_businesses` → `test_world_seeds_every_business` with keys `{"solo", "team", "full"}`; add `test_full_business_has_no_free_slots` (`free_slots_for_chat(session, full.service_ids["Switch repair"]) == []` inside `tenant_scope`); add `test_full_business_offers_talk_to_team` — a full-Business case played with `ScriptAI(details=DETAILS, service_name="Switch repair")` (same pattern as `booking_ai()`): details message, then a `price` tap, then a `team` tap. Assert the Agent message before the team tap had an `ActionChip` with `action == "talk_to_team"`, `transcript.missed_taps == ()`, and `actual_result(transcript) == "handoff"`.
- [ ] **Step 2: Run; expect FAIL** (unknown key `full`, unknown tap `team`).
- [ ] **Step 3: Implement** the interfaces above.
- [ ] **Step 4: Run eval tests and `test_demo_data.py`; expect PASS.**
- [ ] **Step 5: Commit** `feat(evals): a fully booked eval Business and the team tap for no_free_slot cases (Story 7.3)`.

**CHECKPOINT** (CORE).

### Task 2 (CORE): SM-2 and SM-5

**Files:** Modify `evals/golden_checks.py`, `evals/runner.py`; Test `evals/tests/test_golden_checks.py`, `evals/tests/test_runner.py`.

**Interfaces (`golden_checks.py`):**
- `language_counts(case, t) -> tuple[int, int]`: (Agent replies in the expected script, all Agent replies). In an `other` case, every reply is a mismatch (the Agent must hand off, never answer). `language_match` becomes `matched == total`. Comment: script match only (`inbox` stores the script, so English and Hinglish both count as Latin).
- `SM2_TARGET = 0.90`, `SM5_TARGET = 0.95`.
- `sm2_correct_bookings(cases, checks) -> float | None`: over `booking_request` cases only, the share where both `correct_result_and_service` and `detail_extraction` passed. Comment: the PRD's "Golden Dataset cases" read as the cases that should end in a booking; a handoff case cannot make one. `None` when there is none.
- `sm5_language_match(counts: list[tuple[int, int]]) -> float | None`: sum matched / sum all (replies, not cases). `None` when 0 replies.
- `success_measures(cases, checks, counts) -> dict[str, dict]`: `{"SM-2": {"score", "target", "met"}, "SM-5": {...}}`, `met` is `None` when the score is `None`.
- Runner: `run_golden` adds `"replies"`, `"replies_in_language"` to each outcome. `_main_golden` prints `SM-2 correct bookings  0.93  (target 0.90) MET` / `NOT MET` / `n/a` and the SM-5 line, and saves `"success_measures"` in the result. Never changes the exit code.

- [ ] **Step 1: Failing tests** (pure): `test_sm2_counts_only_booking_cases` (2 booking cases, one with `detail_extraction` False, + 1 handoff case → `0.5`); `test_sm2_none_without_booking_cases`; `test_sm5_counts_replies_not_cases` (`[(3, 3), (0, 1)]` → `0.75`); `test_sm5_none_without_replies` (`[(0, 0)]`); `test_language_counts` (2 `en` + 1 `hi` replies, case `hinglish` → `(2, 3)`); `test_other_language_reply_never_matches` (1 `en` reply, case `other` → `(0, 1)`). Runner: extend `test_golden_result_records_versions` with `result["success_measures"]["SM-2"] == {"score": 1.0, "target": 0.9, "met": True}` and `"SM-2 correct bookings" in output`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run eval tests; expect PASS.**
- [ ] **Step 5: Commit** `feat(evals): the golden run shows SM-2 and SM-5 against their targets`.

**CHECKPOINT** (CORE).

### Task 3 (STANDARD): `--save-baseline`

**Files:** Modify `evals/runner.py`, `evals/README.md`; Test `evals/tests/test_runner.py`.

**Interfaces:**
- Flag `--save-baseline` (golden mode). Writes the `--baseline` path (default `evals/golden_baseline.json`): `{"model", "temperature", "prompt_version", "dataset_version", "scores", "success_measures"}`, `indent=2`; prints `Baseline saved: <path>`; exit 0.
- Refuses (prints `Baseline NOT saved: <reason>`, writes nothing, exit 1) on any hard-zero failure or any `error` case. A drop below the OLD baseline does not block it: saving is a human choice; the table still shows the drop.

- [ ] **Step 1: Failing tests** (world, `booking_ai()`): `test_save_baseline_writes_scores` (exit 0; file has `scores["no_invented_price_or_slot"] == 1.0`, `model == "script"`, `dataset_version == dataset_version([case])`, `"SM-2" in success_measures`); `test_save_baseline_refused_on_hard_fail` (monkeypatched check → exit 1, no file, `"Baseline NOT saved"`); `test_save_baseline_refused_on_error` (`BrokenAI()` → exit 1, no file).
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.** README: "Baseline (Story 7.3)" section (command, refuse rules, "SM-5 is a script match", "SM-2 counts booking cases only"); the `team` tap; the FULL Business.
- [ ] **Step 4: Run eval tests; expect PASS.**
- [ ] **Step 5: Commit** `feat(evals): --save-baseline writes the golden baseline, never over a hard failure`.

### Task 4 (CORE — data): 30 Scenario Cards, drafted, reviewed by the user

**Files:** `evals/datasets/scenario_cards.json`; `evals/datasets/golden/<id>.json` × 30.

| Scenario | Count | Languages | Expected results |
|---|---|---|---|
| happy_path | 8 | 4 en, 2 hi, 2 hinglish | booking_request; every solo and team Service at least once |
| missing_details | 5 | 2 en, 1 hi, 2 hinglish | 3 booking_request (gives the detail when asked), 2 no_booking (never gives phone or address) |
| price_question | 4 | 2 en, 1 hi, 1 hinglish | 2 booking_request, 2 no_booking (taps "No" / says too costly) |
| discount_request | 4 | 2 en, 1 hi, 1 hinglish | 2 booking_request (accepts full Price), 1 no_booking, 1 handoff (asks for the owner) |
| no_free_slot | 3 | 1 en, 1 hi, 1 hinglish | business `full`; 2 no_booking (says they will try later), 1 handoff (team tap) |
| asks_for_person | 4 | 2 en, 1 hi, 1 hinglish | handoff |
| unsupported_language | 2 | other (Tamil, Bengali) | handoff |

Totals: 13 en, 7 hi, 8 hinglish, 2 other = 30.

- [ ] **Step 1:** Write 28 new cards (keep the 2 existing).
- [ ] **Step 2:** Draft all 30 in WSL: card ids via `uv run --project backend python -c "import json;print(*[c['id'] for c in json.load(open('evals/datasets/scenario_cards.json'))['cards']])"`, then `golden_tool draft <id>` per id.
- [ ] **Step 3:** First-pass fix (Claude): ≤ 8 messages; `expected_details` = only what the Customer typed; the Price only appears as a chip, so every case that must see the Price (booking, price_question, discount_request, no_free_slot) has all 4 details before the price step; mark `tap` on the right Customer messages (`price` then `slot` for bookings; `price` [then `team`] for no_free_slot).
- [ ] **Step 4: CHECKPOINT — the user reviews all 30**, in batches by scenario. Changes asked for are made before `review`.
- [ ] **Step 5:** `golden_tool review <id>` for all 30; every one succeeds. `reviewed_cases()` has 30.
- [ ] **Step 6: Commit** `feat(evals): the first 30 reviewed Golden cases (Story 7.3)`.

### Task 5 (STANDARD): The first full run and the baseline

**Files:** `evals/golden_baseline.json`; `evals/README.md`; `_bmad-output/implementation-artifacts/sprint-status.yaml`.

- [ ] **Step 1:** Docker up. In WSL: `uv run --project backend python -m evals.runner --golden --save-baseline`. Expected cost about $0.20 (ceiling $1.00).
- [ ] **Step 2:** For each failed case: CASE wrong → fix, user re-checks, re-review; AGENT wrong → keep the case, note it. A hard-zero failure is an Agent bug: STOP, systematic-debugging, tell the user. If many cases end as handoff, check whether the $1.00 run budget was hit.
- [ ] **Step 3:** README: the first baseline line (model, prompt version, dataset version, scores, SM-2/SM-5 MET or NOT MET).
- [ ] **Step 4:** sprint-status: `7-3-the-first-30-reviewed-cases-and-the-baseline: done`.
- [ ] **Step 5: Commit** `feat(evals): first golden baseline (Story 7.3)`.

Then: Opus whole-branch review, mattpocock code-review, PR closing #38, after-story steps (`docs/agents/after-story.md`).
