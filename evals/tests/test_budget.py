# Tests for evals/engine/budget.py: the dollar limit of one local judge run (Story 7.4, EVAL_BUDGET_USD).
import pytest

from app.modules.agent.ai import AIFailed, AIReply
from evals.engine.budget import BudgetMeter, BudgetSpent, MeteredAI, budget_from_env


def test_budget_default_is_050(monkeypatch):
    # Behaviour: with no EVAL_BUDGET_USD set, a run may spend at most $0.50 (AD-17).
    monkeypatch.delenv("EVAL_BUDGET_USD", raising=False)
    assert budget_from_env() == 0.50


@pytest.mark.parametrize("value", ["abc", "0", "-1", "nan", "inf"])
def test_budget_rejects_bad_values(monkeypatch, value):
    # Behaviour: a budget that is not a number above 0 stops the run at the start, never "no limit".
    monkeypatch.setenv("EVAL_BUDGET_USD", value)
    with pytest.raises(ValueError, match="EVAL_BUDGET_USD"):
        budget_from_env()


def test_meter_adds_real_price():
    # Behaviour: a call costs what pricing.py says: gpt-6-luna is $0.10 per million input tokens.
    meter = BudgetMeter(0.50)
    meter.add("gpt-6-luna", 1_000_000, 0)
    assert meter.spent_usd == pytest.approx(0.10)


def test_meter_free_model_costs_nothing():
    # Behaviour: the scripted and fake AIs have no price, so they cost $0.
    meter = BudgetMeter(0.50)
    meter.add("script", 1_000_000, 1_000_000)
    assert meter.spent_usd == 0.0


def test_check_stops_at_limit():
    # Behaviour: once the spend reaches the limit, the next step must not start.
    meter = BudgetMeter(0.10)
    meter.check()  # nothing spent yet: no stop
    meter.add("gpt-6-luna", 1_000_000, 0)
    with pytest.raises(BudgetSpent):
        meter.check()


class OneAnswerAI:
    """A test AI: gives one fixed answer, or raises one fixed error."""

    model_id = "gpt-6-luna"
    max_output_tokens = 1024
    temperature = 0.0

    def __init__(self, answer=None, error=None):
        self.answer, self.error = answer, error

    def reply(self, system, turns, timeout_seconds, tools=(), steps=(), may_call_tools=True):
        if self.error:
            raise self.error
        return self.answer


def test_metered_ai_counts_a_reply():
    # Behaviour: every reply through MeteredAI adds its cost, and the reply is passed on unchanged.
    meter = BudgetMeter(0.50)
    answer = AIReply(text="ok", input_tokens=1_000_000, output_tokens=0)
    ai = MeteredAI(OneAnswerAI(answer=answer), meter)
    assert ai.reply("system", [], 5.0) is answer
    assert (ai.model_id, ai.max_output_tokens, ai.temperature) == ("gpt-6-luna", 1024, 0.0)
    assert meter.spent_usd == pytest.approx(0.10)


def test_metered_ai_counts_failed_calls():
    # Behaviour: a refused or cut-off reply is still billed, so its tokens count; the error is passed on.
    meter = BudgetMeter(0.50)
    ai = MeteredAI(OneAnswerAI(error=AIFailed("cut off", 1_000_000, 0)), meter)
    with pytest.raises(AIFailed, match="cut off"):
        ai.reply("system", [], 5.0)
    assert meter.spent_usd == pytest.approx(0.10)


def test_metered_ai_bill_unknown_counts_worst_output():
    # Behaviour: a timeout may still be billed with no token counts, so count the most it can write.
    meter = BudgetMeter(0.50)
    ai = MeteredAI(OneAnswerAI(error=AIFailed("timeout", bill_unknown=True)), meter)
    with pytest.raises(AIFailed):
        ai.reply("system", [], 5.0)
    assert meter.spent_usd == pytest.approx(1024 * 0.50 / 1_000_000)
