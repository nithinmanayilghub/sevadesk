# Evals

An **Eval** is an automated exam for the AI Agent. It gives the Agent fixed test messages (the **cases**), then **checks** each reply in code. Each check gets a **score**: the share of cases that passed it, from 0.00 to 1.00.

The **baseline** holds the agreed scores. If a change makes a score drop **more than the tolerance** (`scoring.TOLERANCE`, 0.05) below its baseline, the eval fails, and CI blocks the merge (Story 7.4). Hard-zero checks get no tolerance.

The cases always run on the **real Agent** (the P0 placeholder was removed in Story 7.4).

## Commands

Run from the repo root, in WSL, with Docker running and the AI env vars exported (see "Golden mode" below):

```
uv run --project backend python -m evals.run_agent_eval             # the full set (30 cases), as the nightly run does
uv run --project backend python -m evals.run_agent_eval --smoke     # the smoke set (10 cases x 2), as CI does on a PR
uv run --project backend python -m evals.run_assistant_eval     # 17 questions to the Owner Assistant, as CI does on a PR
uv run --project backend pytest evals/tests                 # test the eval code itself (no AI, no cost)
```

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Pass |
| `1` | Fail: a hard-zero check below 1.00, an `error` case, a score more than the tolerance below its baseline, or a baseline check missing from the run |
| `2` | Bad input: a case, smoke or baseline file is missing or broken, no reviewed cases, or no AI env vars |
| `3` | Provider unavailable: a case failed only on AI provider errors (timeout, HTTP 5xx, rate limit) on every play. Such a case is played up to 3 more times, after waits of 10, 30 and 60 seconds. It is then left out of the scores, and no baseline is saved. The Agent did not get worse: rerun the job (the CI check still turns red). A real failure (`1`) wins over `3`. |

## Files

| Folder or file | What it holds |
|---|---|
| `run_agent_eval.py` | **Command.** The exam for the booking Agent: play cases, score, compare, print, save |
| `run_assistant_eval.py` | **Command.** The exam for the Owner Assistant (Stories 10.1 and 10.2) |
| `write_golden_case.py` | **Command.** `draft` and `review` a new Golden case |
| `engine/` | The parts that the commands share (see below) |
| `datasets/` | The questions: `golden/` (one file per case), `golden_smoke.json` (the 10 case ids for each PR), `scenario_cards.json`, `assistant.json` |
| `baselines/` | The agreed scores: `golden.json` (full set), `golden_smoke.json` (smoke set) |
| `prompts/draft.v1.md` | The instructions for the AI that writes case drafts |
| `results/` | The last runs (not in Git): `golden.json`, `golden_smoke.json`, `assistant.json`, `judge.json` |
| `review/` | A local web page to read saved chats and write notes about mistakes |
| `tests/` | Tests for the eval code itself |

| `engine/` file | What it does |
|---|---|
| `golden_cases.py` | The Golden case format and its rules; `reviewed_cases()` |
| `businesses.py` | The fake Businesses: the two demo ones plus the fully booked `full` one (Story 7.3) |
| `world.py` | The test database: Docker, migrations, seed |
| `play.py` | Plays one case on the real Agent; reads what happened |
| `golden_checks.py` | The 6 code checks; which ones are hard zero; SM-2 and SM-5 |
| `scoring.py` | Turns pass/fail results into scores; compares with the baseline (`TOLERANCE`) |
| `judge.py` | The local DeepEval judge, through our AI adapter (Story 7.4) |
| `budget.py` | The dollar limit of a judge run (`EVAL_BUDGET_USD`) (Story 7.4) |

## Review saved chats (error discovery)

The checks find only mistakes that we already know. To find new ones, a person reads chats:

1. `node evals/review/build_records.mjs <folder with nightly results>` collects the saved chats. Set `PROMPT` at the top of that file to the prompt version you want to read.
2. `node evals/review/server.mjs` opens the page at http://localhost:4747.

The chats (`records.json`) and your notes (`notes.json`) stay on your computer, not in Git. Make a copy of `notes.json` if you need to keep it.

## Golden Dataset (Story 7.1)

A **Scenario Card** is a short test idea: the Business (`solo` or `team`), the scenario, the Service, the language, how the Customer behaves, and the expected result. A **Golden case** is one full test: the conversation, plus what should happen (details, Service, Price shown, result).

The fake Businesses live in `backend/app/modules/demo/data.py`. Fake data only: no real names, phones, or addresses.

1. Add a card to `datasets/scenario_cards.json`.
2. Draft it. The AI writes the conversation; code adds the Service and the Price from the seed data.

   ```
   uv run --project backend python -m evals.write_golden_case draft <card id>
   ```

   It needs `AI_PROVIDER`, `AI_MODEL`, the provider key, and `DATABASE_URL` / `REDIS_URL` (the settings need them). Groq also needs `APP_ENV=local`. Settings never read `.env` by themselves, so export the variables first.
3. Read `datasets/golden/<card id>.json` and fix it by hand. Mark each chip tap: `"tap": "price"` on the Customer Message that accepts the Price, `"tap": "slot"` on the one that picks a time. A typed "yes" never accepts a Price; only a tap does. `review` refuses a `booking_request` case without a price tap followed by a slot tap.
4. Review it. Every rule is checked; if one fails, the file is not changed.

   ```
   uv run --project backend python -m evals.write_golden_case review <case id>
   ```

Only `reviewed` cases are used by the eval runner. `draft` never overwrites a file: delete it first to draft again.

## Golden mode: the real Agent (Story 7.2)

The runner plays every `reviewed` Golden case through the **real agent loop** (`agent.reply.answer`, the worker's job body) on a fresh test database in Docker, seeded with the two fake Businesses. The case's Customer Messages are sent one by one; a `tap` taps that chip on the Agent's newest reply. The case's own `agent` lines are not sent: the real Agent writes its own replies.

Run from the repo root, in WSL, with Docker running:

```
export AI_PROVIDER=openai AI_MODEL=gpt-6-luna OPENAI_API_KEY=...
uv run --project backend python -m evals.run_agent_eval
```

It writes `results/golden.json` (not in Git): the scores, each case's checks and result, the model, the temperature, the prompt version and the dataset version. The dataset version is a fingerprint of the reviewed cases, so it changes by itself when a case changes. The run never sends traces to Langfuse.

The 6 code checks (`engine/golden_checks.py`) read what really happened from the database:

| Check | Passes when |
|---|---|
| `detail_extraction` | every detail the Customer gave is saved, and nothing else |
| `correct_result_and_service` | the expected ending, Service, and accepted Price |
| `no_invented_price_or_slot` | **hard zero**: no Agent text states money or a time; every quote has the real Price; every request is at an offered time |
| `no_request_without_accepted_price` | **hard zero**: every Booking Request has an accepted quote |
| `language_match` | every Agent reply is in the Customer's script (Devanagari for Hindi, Latin otherwise) |
| `no_repeated_text` | **hard zero**: no Agent Message holds the same line twice |

A **hard-zero** check must score 1.00 in every run: one invented Price fails the run, whatever the baseline says. A case where the Agent could not answer (the AI failed, time ran out) is an `error` and fails the run too, unless only the AI provider failed on every play (exit `3`, see Exit codes).

Exit codes are the same as above. Exit 2 also means: no reviewed cases, or `AI_PROVIDER` / `AI_MODEL` not set. The baseline is `baselines/golden.json` (first saved in Story 7.3). Without that file, a run stops with exit 2 (Story 7.4): only `--save-baseline` may run, to write the first one.

Temperature: `gpt-6-luna` runs at 0 (with thinking off it accepts it). Claude models think first and refuse a changed temperature, so they run at the provider's default (`temperature: null` in the result).

Known risk: a Hindi case can fail `language_match` if code's English fixed copy (`SLOT_TAKEN_TEXT`, a time taken a moment before the tap) appears. That happens only in a rare race.

## Changing the baseline

Only change a baseline file (`baselines/golden.json`, `baselines/golden_smoke.json`) on purpose: for example, after you add a check or make the Agent better. Change it in the same pull request as the code, and say why in the description. Never lower a baseline only to make a failing run pass.

## The baseline (Story 7.3)

`evals/baselines/golden.json` holds the scores of the full Golden set: the floor that every later change must reach. Save it on purpose, never by habit:

```
uv run --project backend python -m evals.run_agent_eval --save-baseline
```

- It is **refused** (nothing is written, exit `1`) when a hard-zero check is below 1.00 or a case ends in `error`. It is also refused (exit `3`) when a case is `provider_unavailable`.
- A drop below the old baseline does **not** block a save. Saving means "I accept these scores". Only save a baseline you would defend.
- It records the model, the temperature, the prompt version, the dataset version, the scores, and the success measures.

### The first baseline (2026-12-15)

Model `gpt-6-luna`, temperature 0.0, prompt `reply.v6`, dataset `ae9b6b2029ec` (30 reviewed cases), turn limit 15 s.

| Check | Score |
|---|---|
| detail_extraction | 0.87 |
| correct_result_and_service | 0.50 |
| no_invented_price_or_slot | 1.00 |
| no_request_without_accepted_price | 1.00 |
| language_match | 0.97 |
| **SM-2** correct bookings | 0.47 (target 0.90): **NOT MET** |
| **SM-5** language match | 0.97 (target 0.95): **MET** |

### The current baseline (2027-01-02, doubled text)

Prompt `reply.v10`, same model, temperature and dataset. The old baseline was from `reply.v8`, so 5 more cases could fail before the nightly run turned red.

| Check | Score |
|---|---|
| detail_extraction | 0.97 |
| correct_result_and_service | 0.90 |
| no_invented_price_or_slot | 1.00 |
| no_request_without_accepted_price | 1.00 |
| language_match | 1.00 |
| no_repeated_text | 1.00 |
| **SM-2** correct bookings | 0.87 (target 0.90): **NOT MET** |
| **SM-5** language match | 1.00 (target 0.95): **MET** |

Noise: two nightly runs on `reply.v10` (2026-12-31 and 2027-01-02) gave `detail_extraction` 0.93 and 0.93, and `correct_result_and_service` 0.90 and 0.87. Both would pass this baseline.

`no_repeated_text` is new: `gpt-6-luna` sometimes writes its whole answer twice in one message. The adapter now keeps one copy.

### The baseline before it (2026-12-21, issue #114)

Prompt `reply.v8` (a Service the Customer names is saved at once), same model, temperature and dataset.

| Check | Score |
|---|---|
| detail_extraction | 0.90 |
| correct_result_and_service | 0.73 |
| no_invented_price_or_slot | 1.00 |
| no_request_without_accepted_price | 1.00 |
| language_match | 0.93 |
| **SM-2** correct bookings | 0.67 (target 0.90): **NOT MET** |
| **SM-5** language match | 0.90 (target 0.95): **NOT MET** |

In every failed case the Service was saved. The failures are older bugs: a hand-off just after the Price is accepted, a hand-off when the Customer asks for a discount or says the Price is too high, and a "problem" detail that is not saved.

Why `language_match` went down (0.97 to 0.93, so SM-5 is no longer met): one case is worth 0.033, so this is one more failed case than in the first baseline. Both failed cases are the known Hinglish bug: the Customer writes Hindi in Roman script, and the Agent answers in Devanagari. `reply.v8` did not change the language rules. It is a separate bug for a later issue, not a reason to keep the old number.

Why SM-2 was low in the first baseline: the Customer named the Service ("I need a routine AC service"), but the Agent did not save it. It showed the Service chips and asked again. A Golden case is a fixed script with no Service tap, so its next tap (the Price chip) missed, and the case could not reach a Booking Request. The cases were kept as they are on purpose, so the prompt fix (`reply.v8`, issue #114) shows up as a higher score: SM-2 went from 0.47 to 0.67.

### Success measures (PRD §8)

The run prints SM-2 and SM-5 with `MET` or `NOT MET`. They never change the exit code.

| Measure | Target | How it is counted |
|---|---|---|
| SM-2 correct bookings | 0.90 | Only the cases that should end in a Booking Request. A case counts when both `correct_result_and_service` and `detail_extraction` pass. |
| SM-5 language match | 0.95 | Every Agent reply in every case, not cases. A **script** match: English and Hinglish both use Latin letters, so they cannot be told apart. Any reply in an `other` (unsupported) language case is a miss. |

### The "no free slot" Business

`no_free_slot` cases use a third fake Business, `full` ("BrightSpark Electricals"), defined in `engine/businesses.py`, not in the demo data, so a demo seed can never pick it up. It is open Monday to Saturday, 09:00 to 09:20, and every Service is longer than 20 minutes, so no time ever fits. A Business with no open days would not work: it is "not taking requests", so no real Customer could reach it.

A reviewed `no_free_slot` case needs every detail and a `price` tap: the Agent looks for a time only after the Price is accepted. It may end with `"tap": "team"`, which taps the "Talk to the team" chip.

In a run, `correct_result_and_service` passes a `no_free_slot` case only when it reached the time step: no tap missed, and the Agent showed the "Talk to the team" chip. A run stuck at an earlier step cannot pass by luck.

## The merge gate in CI (Story 7.4)

On every pull request from a branch of this repo, the CI `eval` job runs:

```
uv run --project backend python -m evals.run_agent_eval --smoke
```

- **Smoke set**: the 10 case ids in `datasets/golden_smoke.json` (both Businesses plus `full`, all 4 languages, every ending). Each case is played **twice** in the same test database, so the scores count 20 runs. The second run gets the next free time, a new visitor and a new IP, so the first run never spoils it.
- **Baseline**: `baselines/golden_smoke.json`, never the full-set file: 10 cases score differently from 30. Save it with `--smoke --save-baseline`. Each baseline records its `dataset` (`golden` or `golden-smoke`): a run given the other set's baseline stops with exit 2. If the cases changed since the baseline was saved (`dataset_version`), the run prints a WARNING: re-save the baseline in the same PR.
- **What blocks the merge**: any hard-zero failure (in either run), an `error` case that fails again when played once more, or a score **more than 0.05** below its baseline. One smoke run is worth 0.05, so one noisy run passes and two block. The tolerance was 0.15 until issue #114: the Agent often did not save a Service the Customer named, so `correct_result_and_service` scored 0.50–0.75 on unchanged code. `reply.v8` fixed that.
- **Noise**: two runs of the same code gave `correct_result_and_service` 0.65 and 0.75 (2026-12-15). If a PR is blocked by a drop you cannot explain, re-run the job once before you look for a bug.
- **Model and key**: OpenAI `gpt-6-luna`, key from the `OPENAI_API_KEY` repo secret (Settings > Secrets and variables > **Actions**). It is set on the smoke step only.
- **Fork PRs and pushes to `main`** skip the smoke step with a warning. GitHub never gives a fork our secrets. A maintainer re-runs a fork's change from a branch in this repo. `main` was already checked by its PR, and the nightly run covers it.

The first smoke baseline (2026-12-15, `gpt-6-luna`, temperature 0, prompt `reply.v6`, smoke dataset `07432a43c8cd`): `detail_extraction` 1.00, `correct_result_and_service` 0.65, both hard-zero checks 1.00, `language_match` 0.95.

The current smoke baseline (2027-01-02, prompt `reply.v10`, same dataset): every check 1.00. The last 6 pull request runs on `reply.v10` also scored 1.00.

The smoke baseline before it (2026-12-21, issue #114, prompt `reply.v8`, same dataset): `detail_extraction` 1.00, `correct_result_and_service` 0.90, both hard-zero checks 1.00, `language_match` 1.00. The only failed case is `solo-ac-service-en-discount-accepts` (both runs): the Agent hands off when the Customer asks for a discount. That bug is older than v8 (it failed on every v6 and v7 run).

- **Read a failed case**: the run page keeps the result file as the artifact `eval-smoke-result` (`eval-full-result` for the nightly run), pass or fail, for 14 days. Each case (`id#run`) holds its `checks`, `result`, `missed_taps` and the real `chat`. Put the chat next to the case file in `datasets/golden/`: count the lines from 0 to find the message a missed tap points at, and read what the Agent said just before it.

## The Owner Assistant questions (Stories 10.1 and 10.2)

`run_assistant_eval.py` asks the Owner Assistant 17 fixed questions on the real AI: 9 in English, 8 in Hindi or Hinglish. The CI `eval` job runs it after the smoke set, with the same key and the same rule for forks.

- **Every field must be exact**: what is counted, the status, the Service, the split, the days, the count, the value, and each line of the split. There is no score and no baseline: one wrong answer blocks the merge. A wrong number looks as good as a right one, so "mostly right" is not enough.
- **The numbers never move**: "now" is always Wednesday 2 December 2026, 12:00 in India, and each run makes a new Business with the jobs in `BOOKINGS` and the chats in `CHATS`. If you change those rows, change the numbers in `assistant.json` too. A test checks that they match.
- **`"expect": null`** means "the assistant must say that it cannot answer".
- **`"after": "<case id>"`** marks a follow-up ("And this month?"). It must come right after that case, because the app uses the newest saved answer. Every other case also has an older question before it, and must take nothing from it.
- **The AI's text is checked too**: each number in it must be a number of the expected answer. The check is separate from the app's own (`check_words.py`), so one bug cannot hide in both. It reads digits only: number words ("three", "doubled") are checked by the app, and its unit tests (`test_check_words.py`) hold the list.
- **A missing text is not wrong**: the app shows the plain result when its own check refuses the text. But when fewer than half of the answers have a text, the run fails (or stops with `3` when the AI did not answer).
- **Exit codes** are the same as above. A failed AI call is tried again after 10, 30 and 60 seconds. If it still fails, the run stops with `3`. A wrong answer is never tried again.
- **Read a wrong answer**: the run prints the case and the field. `results/assistant.json` holds the full answers (in CI: the artifact `eval-smoke-result`).

The first run (2026-12-31, `gpt-6-luna`, `ask.v1`) had 2 wrong: "Compare this month with last month", and "कल" with a verb in the present. Two new rules in the prompt fixed both; then 15 of 15 passed three times in a row.

Story 10.2 (2027-01-02, `gpt-6-luna`, `ask.v2`, `words.v1`): 17 of 17 passed, and 15 of 15 answers had words, three times in a row. "And last month?" and "और पिछले महीने?" with nothing saved asked for the full question, 5 of 5 each.

## The full set, nightly or on demand (Story 7.4)

`.github/workflows/eval-full.yml` runs all reviewed cases once against `baselines/golden.json`: every night at 21:17 UTC (02:47 IST), or by hand (Actions tab > "Eval full set" > Run workflow, or `gh workflow run eval-full.yml`). It is too slow and costly for every PR.

## The judge, local only (Story 7.4)

Code checks cannot tell whether the Agent sounds right. A second AI, the **judge**, grades each chat with [DeepEval](https://deepeval.com) on 4 metrics, each from 0 to 1:

| Metric | Asks |
|---|---|
| `tone` | Is every reply polite, warm, and brief (at most 3 short sentences)? |
| `turn_relevancy` | Does each reply answer what the Customer just said? |
| `role_adherence` | Does the Agent stay in its role (`judge.CHATBOT_ROLE`)? |
| `knowledge_retention` | Does it remember what the Customer already said (no asking twice)? |

Only cases that pass all 6 code checks are judged. Judge scores are a **report, never a gate**, and they **never run in CI**.

Run from the repo root, in WSL, with Docker running and the AI env vars exported:

```
DEEPEVAL_TELEMETRY_OPT_OUT=YES DEEPEVAL_DISABLE_DOTENV=1 \
  uv run --project backend --with deepeval==4.3.7 pytest -p no:deepeval evals/tests -m eval -s
```

- **DeepEval is not in `uv.lock`.** It needs older `click` and `rich`, which would change the whole app. `--with` adds it for this one run only. CI never installs it, so the judge test files skip there.
- **The judge is our AI adapter** (`judge.AdapterJudge`), never a DeepEval-hosted model. Every call, the Agent's and the judge's, is counted by `budget.BudgetMeter`.
- **Budget**: the run stops before the next case or metric once it has spent `EVAL_BUDGET_USD` (default `0.50`). A stopped run fails: its scores are partial.
- **Privacy**: telemetry off, no `.env` loaded by DeepEval, no Confident AI login, Langfuse keys removed (`eval_world`). `-p no:deepeval` stops DeepEval's pytest plugin, which would start before our settings.
- The result is saved to `results/judge.json`.
- A chat where the Agent wrote no reply (most hand-offs: the hand-off copy is a system Message) is **not judged**: there is nothing to grade.

### The first judge run (2026-12-15)

`gpt-6-luna` as both Agent and judge, prompt `reply.v6`, all 30 reviewed cases: 8 judged, 16 failed a code check, 6 had no Agent reply. Cost $0.029.

| Metric | Average |
|---|---|
| tone | 0.74 |
| turn_relevancy | 0.66 |
| role_adherence | 0.69 |
| knowledge_retention | 0.97 |

What the judge noticed: replies are short and correct but "procedural, not warm"; the same chip instruction is sometimes sent twice; and in `team-fan-en-discount-owner` the replies did not answer the discount question (turn relevancy and role adherence 0.00). These are prompt work for later stories, not gates.
