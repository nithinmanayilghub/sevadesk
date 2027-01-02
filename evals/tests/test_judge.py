# Tests for evals/engine/judge.py: the local DeepEval judge (Story 7.4). DeepEval is not in the lock file: it is
# added only for judge runs (uv run --with deepeval==4.3.7). CI never has it, so these tests skip there.
import dataclasses

import pytest

pytest.importorskip("deepeval")

from app.modules.agent.ai import AIReply, Turn  # noqa: E402
from evals.engine import judge  # noqa: E402
from evals.engine.budget import BudgetMeter, BudgetSpent  # noqa: E402
from evals.tests.test_golden_checks import case, clean  # noqa: E402


class RecordingAI:
    """A test AI: records each call and answers with fixed text."""

    model_id = "script"
    max_output_tokens = 1024
    temperature = 0.0

    def __init__(self, text: str = '{"verdict": "yes"}'):
        self.text = text
        self.calls: list[dict] = []

    def reply(self, system, turns, timeout_seconds, tools=(), steps=(), may_call_tools=True):
        self.calls.append({"system": system, "turns": turns, "may_call_tools": may_call_tools})
        return AIReply(text=self.text, input_tokens=10, output_tokens=5)


def test_generate_sends_the_prompt_as_one_customer_turn_without_tools():
    # Behaviour: DeepEval's prompt reaches OUR adapter as one Customer turn, and the judge may not call tools.
    ai = RecordingAI()
    judge.AdapterJudge(ai).generate("Score this chat.")
    [call] = ai.calls
    assert call["turns"] == [Turn("customer", "Score this chat.")]
    assert call["may_call_tools"] is False
    assert call["system"] == judge.JUDGE_SYSTEM


def test_generate_returns_the_reply_text():
    # Behaviour: the AI's text goes back unchanged, schema or not: DeepEval itself trims it to the JSON part.
    ai = RecordingAI('```json\n{"verdict": "yes"}\n```')
    assert judge.AdapterJudge(ai).generate("p", schema=dict) == '```json\n{"verdict": "yes"}\n```'


def test_test_case_maps_customer_to_user_and_agent_to_assistant():
    # Behaviour: the judge sees the chat as it happened, in DeepEval's roles, with the Agent's job attached.
    transcript = dataclasses.replace(clean(), chat=(("customer", "Hi"), ("agent", "Hello! How can I help?")))
    test_case = judge.test_case_for(case(), transcript)
    assert [(t.role, t.content) for t in test_case.turns] == [("user", "Hi"), ("assistant", "Hello! How can I help?")]
    assert test_case.chatbot_role == judge.CHATBOT_ROLE


def test_chat_without_agent_reply_is_not_judged():
    # Regression (first real judge run): a hand-off chat has no Agent reply (the hand-off copy is a system
    # Message), and the judge scored its tone 0.00 for "no assistant replies". Nothing to grade = not judged.
    only_customer = dataclasses.replace(clean(), chat=(("customer", "I want to talk to a person"),))
    assert judge.has_agent_reply(only_customer) is False
    assert judge.has_agent_reply(chat_transcript()) is True


class FakeMetric:
    """A test metric: gives a fixed score, or raises a fixed error."""

    def __init__(self, score=None, error=None):
        self.score_to_give, self.error = score, error

    def measure(self, test_case):
        if self.error:
            raise self.error
        self.score, self.success, self.reason = self.score_to_give, self.score_to_give >= 0.5, "fine"


def chat_transcript():
    return dataclasses.replace(clean(), chat=(("customer", "Hi"), ("agent", "Hello!")))


def test_judge_case_records_an_error_and_continues():
    # Behaviour: a metric that breaks (bad JSON, a cut-off reply) is an "error"; the next metric still runs.
    metrics = {"broken": FakeMetric(error=ValueError("bad JSON")), "tone": FakeMetric(score=0.9)}
    result = judge.judge_case(case(), chat_transcript(), metrics, BudgetMeter(0.50))
    assert result["broken"] == {"error": "ValueError: bad JSON"}
    assert result["tone"] == {"score": 0.9, "passed": True, "reason": "fine"}


def test_judge_case_stops_at_budget():
    # Behaviour: once the budget is spent, no new metric starts (no more paid calls).
    meter = BudgetMeter(0.10)
    meter.add("gpt-6-luna", 1_000_000, 0)
    with pytest.raises(BudgetSpent):
        judge.judge_case(case(), chat_transcript(), {"tone": FakeMetric(score=0.9)}, meter)


def test_telemetry_is_off():
    # Behaviour: DeepEval sends no usage data home (AD-17); checked with DeepEval's own switch.
    from deepeval.telemetry.client import telemetry_opt_out

    assert telemetry_opt_out() is True


def test_metrics_use_our_judge_in_llm_mode():
    # Behaviour: every metric is scored by OUR adapter; none may switch to a hosted DeepEval model.
    adapter_judge = judge.AdapterJudge(RecordingAI())
    metrics = judge.judge_metrics(adapter_judge)
    assert list(metrics) == ["tone", "turn_relevancy", "role_adherence", "knowledge_retention"]
    assert all(metric.model is adapter_judge for metric in metrics.values())
    assert all(metric.async_mode is False for metric in metrics.values())
    # DeepEval stores the mode as an enum (EvalMode.LLM, value "llm"). Tone (GEval) has no such option.
    for name in ("turn_relevancy", "role_adherence", "knowledge_retention"):
        assert metrics[name].eval_mode.value == "llm"
