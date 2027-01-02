# The dollar limit of one local judge run (Story 7.4, AD-17): EVAL_BUDGET_USD, default $0.50.
#
# Every AI call of the run (the Agent playing the cases AND the judge grading them) goes through
# MeteredAI, which adds that call's cost to one BudgetMeter. The run calls meter.check() BEFORE each
# new step (a case, a metric): once the spend reaches the limit, it stops there.
# Why check between steps, not inside a call: stopping in the middle of the Agent's turn would look
# like an Agent error and spoil that case's result. So a run can pass the limit by at most one step
# (a few cents at most).
import math
import os
from collections.abc import Sequence

from app.modules.agent.ai import AIFailed, AIModel, AIReply, ToolSpec, ToolStep, Turn
from app.modules.agent.pricing import cost_usd

DEFAULT_BUDGET_USD = 0.50


class BudgetSpent(Exception):
    """The run spent its whole budget: no new step may start."""


def budget_from_env() -> float:
    """EVAL_BUDGET_USD as a number above 0 (default 0.50). Anything else stops the run at the start:
    a typo must never mean "no limit"."""
    raw = os.environ.get("EVAL_BUDGET_USD", str(DEFAULT_BUDGET_USD))
    try:
        budget = float(raw)
    except ValueError:
        budget = math.nan
    if not math.isfinite(budget) or budget <= 0:
        raise ValueError(f"EVAL_BUDGET_USD must be a number above 0, e.g. 0.50 (got {raw!r})")
    return budget


class BudgetMeter:
    """Adds up what the run's AI calls cost, in USD."""

    def __init__(self, limit_usd: float):
        self.limit_usd = limit_usd
        self.spent_usd = 0.0

    def add(self, model_id: str, input_tokens: int, output_tokens: int) -> None:
        # A model with no price in pricing.py (the scripted and fake AIs) costs 0.
        self.spent_usd += cost_usd(model_id, input_tokens, output_tokens)

    def check(self) -> None:
        """Raise BudgetSpent once the spend has reached the limit."""
        if self.spent_usd >= self.limit_usd:
            raise BudgetSpent(f"spent ${self.spent_usd:.4f} of the ${self.limit_usd:.2f} budget")


class MeteredAI:
    """An AIModel that passes every call to `inner` and adds its cost to `meter`. It never stops a
    call itself (see the top of this file)."""

    def __init__(self, inner: AIModel, meter: BudgetMeter):
        self.inner = inner
        self.meter = meter
        self.model_id = inner.model_id
        self.max_output_tokens = inner.max_output_tokens
        self.temperature = inner.temperature

    def reply(
        self,
        system: str,
        turns: list[Turn],
        timeout_seconds: float,
        tools: Sequence[ToolSpec] = (),
        steps: Sequence[ToolStep] = (),
        may_call_tools: bool = True,
    ) -> AIReply:
        try:
            answer = self.inner.reply(system, turns, timeout_seconds, tools, steps, may_call_tools)
        except AIFailed as error:
            # A refused or cut-off reply is still billed. A timeout may be billed with no counts:
            # count the most it could write (count too much, never too little, as metered.py does).
            output = self.max_output_tokens if error.bill_unknown else error.output_tokens
            self.meter.add(self.model_id, error.input_tokens, output)
            raise
        self.meter.add(self.model_id, answer.input_tokens, answer.output_tokens)
        return answer
