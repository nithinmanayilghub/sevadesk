# Agent daily cost alert (story 6.3, NFR-7)

A Grafana alert that fires when the Agent's AI spend in the last 24 hours goes above **$0.25**.

**The demo runs OpenAI `gpt-6-luna` ($0.10 in / $0.50 out per 1M tokens), so `cost_usd` is real.**
A typical chat reply costs a small fraction of a cent, so $0.25 a day means unusual traffic.
The price table is `backend/app/modules/agent/pricing.py`. Only a FREE model (Groq, the fake AI) may be
missing from it; a paid model with no price stops the worker from starting (story 6.10).

The guards on cost, in `backend/app/modules/agent/cap.py`:

1. The monthly wallet (story 6.10): all AI spend this UTC month, for every Business together
   (`AGENT_MONTHLY_BUDGET_USD`, default $3). Over it, no AI call: the chat goes to a person.
2. The daily AI-call cap per Business (`AGENT_DAILY_CAP`).
3. This daily cost alert, and the monthly budget warning below.
4. The provider's own monthly budget (for the demo: the OpenAI project's budget, also $3; for
   Claude: the Anthropic Console).

## Where the numbers come from

Each AI call writes one log line from the worker (`backend/app/modules/agent/llm_trace.py`):

- message: `ai call finished`
- fields: `model`, `prompt_version`, `input_tokens`, `output_tokens`, `cost_usd`, `latency_ms`,
  `outcome` (`ok` or `failed`)
- never the Message text (AD-13)

The worker sends logs over OTLP to Grafana Cloud. Loki keeps each field as *structured metadata*
(an extra field stored next to the log line). The service label is
`service_name="sevadesk-worker"`.

## The query (LogQL)

```logql
sum(
  sum_over_time(
    {service_name="sevadesk-worker"} |= "ai call finished" | unwrap cost_usd [24h]
  )
)
```

- `|= "ai call finished"`: keep only the AI-call lines.
- `unwrap cost_usd`: use the field's number as the value.
- `sum_over_time(... [24h])`: add up the last 24 hours. The outer `sum` adds across streams.

**Check once in Explore before you make the alert:** open Explore → Loki, run
`{service_name="sevadesk-worker"} |= "ai call finished"`, open one line, and confirm the field is
named `cost_usd`. If Grafana shows a different name (for example `attributes_cost_usd`), use that
name in `unwrap`.

## Create the alert in Grafana Cloud

1. Alerting → Alert rules → **New alert rule**.
2. Name: `Agent AI cost over $0.25 in 24 h`.
3. Data source: the Grafana Cloud Loki data source. Paste the query above. Query type: *Instant*.
4. Expression: *Threshold*, **is above 0.25**.
5. Evaluate every `5m`, pending period `0s`.
6. **No data handling: OK.** A day with no AI calls gives the query no data. That is not a cost
   problem, so it must not send an email.
7. Folder: `sevadesk`. Contact point: your email.
8. Save.

## Test it once

One reply costs far less than $0.25, so the cost rule will not fire on a single test message. Test the
alert with a COUNT of the same lines instead: it is above 0 whenever one AI call happened.

1. Edit the rule. Replace the query with:

   ```logql
   sum(count_over_time({service_name="sevadesk-worker"} |= "ai call finished" [24h]))
   ```

   Set the threshold to **is above 0**. Save.
2. Send one Customer Message on the demo Chat Page.
3. Within about 5 minutes the alert fires and you get the email. This proves the lines reach Loki,
   the rule runs, and the email works.
4. Put the cost query back (the `unwrap cost_usd` one above) and the threshold `0.25`. Save.

# Monthly budget warning (story 6.10, NFR-7)

A second alert. It fires when AI spend this month passes **80 %** of `AGENT_MONTHLY_BUDGET_USD`.

## Where it comes from

The first AI call that takes the wallet past 80 % writes ONE log line from the worker
(`backend/app/modules/agent/cap.py`), once per UTC month (a Redis flag key, `SET NX`):

- message: `agent budget warning`
- fields: `spent_micro_usd`, `budget_micro_usd` (whole micro-dollars; 1 USD = 1,000,000)
- never any Message text (AD-13)

## Create the alert in Grafana Cloud

1. Alerting → Alert rules → **New alert rule**.
2. Name: `Agent AI budget past 80 %`.
3. Data source: the Grafana Cloud Loki data source. Query type: *Instant*. Query:

   ```logql
   sum(count_over_time({service_name="sevadesk-worker"} |= "agent budget warning" [1h]))
   ```

4. Expression: *Threshold*, **is above 0**.
5. Evaluate every `5m`, pending period `0s`.
6. **No data handling: OK.** Most hours have no warning line; that is normal.
7. Folder: `sevadesk`. Contact point: your email. Save.

## Test it once

1. On a local stack, set `AI_PROVIDER=fake`, `AI_MODEL=fake`, and
   `AGENT_MONTHLY_BUDGET_USD=0.0001` (100 micro-dollars). Restart the worker. Local runs export
   to Grafana Cloud too. (Use the fake AI: a paid model's reserve is about 1,000 micro-dollars,
   more than this whole test budget, so its call is refused before the 80 % check.)
2. Set the wallet to 90 % with `valkey-cli SET spend:global:<YYYY-MM> 90` (the UTC month, e.g.
   `2026-12`). Then send one Customer Message on a local Chat Page. The fake AI reserves 0, so the
   call goes through and the 80 % check writes the warning line.
3. Within about 5 minutes the alert fires and you get the email.
4. Put the AI settings and `AGENT_MONTHLY_BUDGET_USD=3` back, and delete the test keys:
   `valkey-cli DEL spend:global:<YYYY-MM> spend:global:<YYYY-MM>:warned`.

When the budget is used up (100 %), every chat goes to a person with "Connecting you to the team.
Someone will reply here." Each such turn writes `agent fallback saved` with `reason=monthly_budget`.
