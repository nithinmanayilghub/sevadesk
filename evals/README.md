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

## Changing the baseline

Only change `baseline.json` on purpose: for example, after you add a check or make the Agent better. Change it in the same pull request as the code, and say why in the description. Never lower a baseline only to make a failing run pass.
