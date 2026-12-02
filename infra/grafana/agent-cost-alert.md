# Agent daily cost alert (story 6.3, NFR-7)

A Grafana alert that fires when the Agent's AI spend in the last 24 hours goes above **$0.25**.

**Today the demo runs Groq's free tier, so every `cost_usd` is 0 and this alert stays quiet.** Create it
anyway: it guards the day the demo (or any environment) moves to a paid model such as Claude.
The price table is `backend/app/modules/agent/pricing.py`; a model not in it counts as $0.

It is the second guard on cost. The first guard is the daily AI-call cap per Business
(`AGENT_DAILY_CAP`, in `backend/app/modules/agent/cap.py`). The third guard, for a paid model, is
the provider's monthly spend limit (for Claude: the Anthropic Console).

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

On Groq the cost is always 0, so "cost above 0" can never fire. Test the alert with a COUNT of the
same lines instead: it is above 0 whenever one AI call happened.

1. Edit the rule. Replace the query with:

   ```logql
   sum(count_over_time({service_name="sevadesk-worker"} |= "ai call finished" [24h]))
   ```

   Set the threshold to **is above 0**. Save.
2. Send one Customer Message on the demo Chat Page.
3. Within about 5 minutes the alert fires and you get the email. This proves the lines reach Loki,
   the rule runs, and the email works.
4. Put the cost query back (the `unwrap cost_usd` one above) and the threshold `0.25`. Save.
