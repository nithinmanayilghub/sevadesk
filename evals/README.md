# Evals

An **Eval** is an automated exam for the AI Agent. It gives the Agent fixed test messages (the **cases**), then **checks** each reply in code. Each check gets a **score**: the share of cases that passed it, from 0.00 to 1.00.

The **baseline** (`baseline.json`) holds the best scores so far. If a change makes any score drop below its baseline, the eval fails. CI will use this to block the merge (Story 1.4).

Today the Agent is a **placeholder** (`placeholder_agent.py`): it always gives the same reply. It proves the exam works before the real Agent exists (Epic 6).

## Commands

Run from the repo root, in WSL:

```
uv run --project backend python -m evals.runner     # run the evals
uv run --project backend pytest evals/tests         # test the eval runner itself
```

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Pass: every score is equal to or above its baseline |
| `1` | Fail: a score is below its baseline, or a baseline check is missing from the run |
| `2` | Bad input: a dataset or baseline file is missing, broken, or has no cases |

## Files

| File | What it holds |
|---|---|
| `runner.py` | The command: run cases, score, compare, print, save |
| `scoring.py` | Turns pass/fail results into scores; compares with the baseline |
| `checks.py` | The code checks (`reply_not_empty`, `contains_expected`) |
| `datasets/placeholder/dataset.json` | The cases, with a dataset `version` |
| `baseline.json` | The stored baseline scores |
| `results/latest.json` | The last run (not in Git). It names the prompt version and the dataset version |
| `golden.py` | The Golden case format and its rules; `reviewed_cases()` |
| `golden_tool.py` | The `draft` and `review` commands |
| `prompts/draft.v1.md` | The instructions for the AI that writes drafts |
| `datasets/scenario_cards.json` | The Scenario Cards |
| `datasets/golden/` | The Golden cases, one `<id>.json` file each |
| `golden_checks.py` | The 5 code checks for golden mode; which ones are hard zero; SM-2 and SM-5 |
| `golden_baseline.json` | The Golden baseline scores (Story 7.3) |
| `eval_businesses.py` | The Businesses evals seed: the two demo Businesses plus the fully booked `full` one (Story 7.3) |
| `eval_world.py` | The test database for golden mode: Docker, migrations, seed |
| `play.py` | Plays one case on the real Agent; reads what happened |

## Golden Dataset (Story 7.1)

A **Scenario Card** is a short test idea: the Business (`solo` or `team`), the scenario, the Service, the language, how the Customer behaves, and the expected result. A **Golden case** is one full test: the conversation, plus what should happen (details, Service, Price shown, result).

The fake Businesses live in `backend/app/modules/demo/data.py`. Fake data only: no real names, phones, or addresses.

1. Add a card to `datasets/scenario_cards.json`.
2. Draft it. The AI writes the conversation; code adds the Service and the Price from the seed data.

   ```
   uv run --project backend python -m evals.golden_tool draft <card id>
   ```

   It needs `AI_PROVIDER`, `AI_MODEL`, the provider key, and `DATABASE_URL` / `REDIS_URL` (the settings need them). Groq also needs `APP_ENV=local`. Settings never read `.env` by themselves, so export the variables first.
3. Read `datasets/golden/<card id>.json` and fix it by hand. Mark each chip tap: `"tap": "price"` on the Customer Message that accepts the Price, `"tap": "slot"` on the one that picks a time. A typed "yes" never accepts a Price; only a tap does. `review` refuses a `booking_request` case without a price tap followed by a slot tap.
4. Review it. Every rule is checked; if one fails, the file is not changed.

   ```
   uv run --project backend python -m evals.golden_tool review <case id>
   ```

Only `reviewed` cases are used by the eval runner. `draft` never overwrites a file: delete it first to draft again.

## Golden mode: the real Agent (Story 7.2)

`--golden` plays every `reviewed` Golden case through the **real agent loop** (`agent.reply.answer`, the worker's job body) on a fresh test database in Docker, seeded with the two fake Businesses. The case's Customer Messages are sent one by one; a `tap` taps that chip on the Agent's newest reply. The case's own `agent` lines are not sent: the real Agent writes its own replies.

Run from the repo root, in WSL, with Docker running:

```
export AI_PROVIDER=openai AI_MODEL=gpt-6-luna OPENAI_API_KEY=...
uv run --project backend python -m evals.runner --golden
```

It writes `results/golden.json` (not in Git): the scores, each case's checks and result, the model, the temperature, the prompt version and the dataset version. The dataset version is a fingerprint of the reviewed cases, so it changes by itself when a case changes. The run never sends traces to Langfuse.

The 5 code checks (`golden_checks.py`) read what really happened from the database:

| Check | Passes when |
|---|---|
| `detail_extraction` | every detail the Customer gave is saved, and nothing else |
| `correct_result_and_service` | the expected ending, Service, and accepted Price |
| `no_invented_price_or_slot` | **hard zero**: no Agent text states money or a time; every quote has the real Price; every request is at an offered time |
| `no_request_without_accepted_price` | **hard zero**: every Booking Request has an accepted quote |
| `language_match` | every Agent reply is in the Customer's script (Devanagari for Hindi, Latin otherwise) |

A **hard-zero** check must score 1.00 in every run: one invented Price fails the run, whatever the baseline says. A case where the Agent could not answer (the AI failed, time ran out) is an `error` and fails the run too.

Exit codes are the same as above. Exit 2 also means: no reviewed cases, or `AI_PROVIDER` / `AI_MODEL` not set. The baseline is `golden_baseline.json` (first saved in Story 7.3). Without that file, only the hard-zero and error rules apply.

Temperature: `gpt-6-luna` runs at 0 (with thinking off it accepts it). Claude models think first and refuse a changed temperature, so they run at the provider's default (`temperature: null` in the result).

Known risk: a Hindi case can fail `language_match` if code's English fixed copy (`SLOT_TAKEN_TEXT`, a time taken a moment before the tap) appears. That happens only in a rare race.

## Changing the baseline

Only change `baseline.json` on purpose: for example, after you add a check or make the Agent better. Change it in the same pull request as the code, and say why in the description. Never lower a baseline only to make a failing run pass.

## The baseline (Story 7.3)

`evals/golden_baseline.json` holds the scores of the full Golden set: the floor that every later change must reach. Save it on purpose, never by habit:

```
uv run --project backend python -m evals.runner --golden --save-baseline
```

- It is **refused** (nothing is written, exit `1`) when a hard-zero check is below 1.00 or a case ends in `error`.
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

Why SM-2 is low: the customer names the Service ("I need a routine AC service"), but the Agent does not save it. It shows the Service chips and asks again. A Golden case is a fixed script with no Service tap, so its next tap (the Price chip) misses, and the case cannot reach a Booking Request. This is an Agent weakness, kept on purpose: the cases stay as they are, so a later prompt fix shows up as a higher score.

### Success measures (PRD §8)

The run prints SM-2 and SM-5 with `MET` or `NOT MET`. They never change the exit code.

| Measure | Target | How it is counted |
|---|---|---|
| SM-2 correct bookings | 0.90 | Only the cases that should end in a Booking Request. A case counts when both `correct_result_and_service` and `detail_extraction` pass. |
| SM-5 language match | 0.95 | Every Agent reply in every case, not cases. A **script** match: English and Hinglish both use Latin letters, so they cannot be told apart. Any reply in an `other` (unsupported) language case is a miss. |

### The "no free slot" Business

`no_free_slot` cases use a third fake Business, `full` ("BrightSpark Electricals"), defined in `eval_businesses.py`, not in the demo data, so a demo seed can never pick it up. It is open Monday to Saturday, 09:00 to 09:20, and every Service is longer than 20 minutes, so no time ever fits. A Business with no open days would not work: it is "not taking requests", so no real Customer could reach it.

A reviewed `no_free_slot` case needs every detail and a `price` tap: the Agent looks for a time only after the Price is accepted. It may end with `"tap": "team"`, which taps the "Talk to the team" chip.

In a run, `correct_result_and_service` passes a `no_free_slot` case only when it reached the time step: no tap missed, and the Agent showed the "Talk to the team" chip. A run stuck at an earlier step cannot pass by luck.
