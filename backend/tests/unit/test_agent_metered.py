# metered_reply: ONE AI call with the time budget, the daily cap, and the trace around it
# (AD-12, AR-12, NFR-7). Every Agent AI call goes through it, so "every AI call is traced and
# capped" holds by construction. No Redis, no database, no network: the cap is patched, and
# Langfuse exports to memory.
import logging
import time
import uuid

import pytest
import redis
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.modules.agent import cap, metered
from app.modules.agent.ai import AIFailed, AIReply, ToolCall, ToolSpec, ToolStep, Turn
from app.modules.agent.llm_trace import make_langfuse
from app.modules.agent.metered import MIN_AI_SECONDS, NoAIReply, metered_reply

BUSINESS = uuid.uuid4()
TURNS = [Turn("customer", "AC not cooling, call 98765 43210")]


class RecordingAI:
    """Records each call's time limit. Answers, or raises the given AIFailed."""

    model_id = "stub"
    max_output_tokens = 0

    def __init__(self, error=None):
        self.error, self.timeouts = error, []

    def reply(self, system, turns, timeout_seconds, **_):
        self.timeouts.append(timeout_seconds)
        if self.error is not None:
            raise self.error
        return AIReply("Namaste!", 7, 2)


class Slots:
    """Stands in for cap.take_ai_call: records each call; answer is what it returns (or raises)."""

    def __init__(self):
        self.taken, self.answer = [], True

    def take(self, business_id, today=None):
        self.taken.append(business_id)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def slots(monkeypatch):
    stub = Slots()
    monkeypatch.setattr(cap, "take_ai_call", stub.take)
    return stub


@pytest.fixture
def exporter():
    return InMemorySpanExporter()


@pytest.fixture
def langfuse(exporter):
    # Langfuse keeps ONE shared client per public key, so each test gets its own key.
    return make_langfuse(public_key=f"pk-test-{uuid.uuid4()}", secret_key="sk-test", span_exporter=exporter)


def _call(ai, seconds_left, langfuse):
    deadline = time.monotonic() + seconds_left
    return metered_reply(ai, BUSINESS, "reply.v1", "You are the assistant.", TURNS, deadline, langfuse)


def test_counts_one_slot_and_returns_the_reply_within_the_time_left(slots, langfuse):
    ai = RecordingAI()
    assert _call(ai, 5.0, langfuse) == AIReply("Namaste!", 7, 2)
    assert slots.taken == [BUSINESS]
    # The AI gets the time left in the turn, never more.
    assert len(ai.timeouts) == 1 and 4.0 < ai.timeouts[0] <= 5.0


def test_the_call_is_traced(slots, langfuse, exporter):
    _call(RecordingAI(), 5.0, langfuse)
    langfuse.flush()
    assert [span.name for span in exporter.get_finished_spans()] == ["agent_reply"]


def test_too_little_time_skips_the_cap_and_the_call(slots, langfuse):
    # It could not finish and it costs money; and a call we skip must not use up a slot.
    ai = RecordingAI()
    with pytest.raises(NoAIReply) as caught:
        _call(ai, MIN_AI_SECONDS / 2, langfuse)
    assert caught.value.reason == "deadline"
    assert (slots.taken, ai.timeouts) == ([], [])


def test_over_the_cap_makes_no_call(slots, langfuse):
    slots.answer = False
    ai = RecordingAI()
    with pytest.raises(NoAIReply) as caught:
        _call(ai, 5.0, langfuse)
    assert caught.value.reason == "daily_cap"
    assert ai.timeouts == []


def test_redis_down_fails_closed(slots, langfuse):
    # We cannot count, so we do not spend (NFR-7).
    slots.answer = redis.exceptions.ConnectionError("down")
    ai = RecordingAI()
    with pytest.raises(NoAIReply) as caught:
        _call(ai, 5.0, langfuse)
    assert caught.value.reason == "cap_unavailable"
    assert ai.timeouts == []


def test_time_is_measured_again_after_the_cap(monkeypatch, langfuse):
    # Talking to Redis can take up to 2 s: the slot is used, but the AI call is skipped.
    def slow_take(business_id, today=None):
        time.sleep(0.3)
        return True

    monkeypatch.setattr(cap, "take_ai_call", slow_take)
    ai = RecordingAI()
    with pytest.raises(NoAIReply) as caught:
        _call(ai, MIN_AI_SECONDS + 0.2, langfuse)
    assert caught.value.reason == "deadline"
    assert ai.timeouts == []


def test_ai_failure_logs_the_class_name_only(slots, langfuse, caplog):
    # A provider's error text could quote the Customer (AD-13): only the short reason is logged.
    ai = RecordingAI(error=AIFailed("NotFoundError", 5, 0))
    with caplog.at_level(logging.WARNING), pytest.raises(NoAIReply) as caught:
        _call(ai, 5.0, langfuse)
    assert caught.value.reason == "ai_failed"
    assert slots.taken == [BUSINESS]  # a failed call still counts: the provider may bill it
    failed = [r for r in caplog.records if r.getMessage() == "agent reply failed"]
    assert len(failed) == 1 and failed[0].error == "NotFoundError"
    assert "98765" not in caplog.text


def test_metered_reply_is_the_only_caller_of_the_cap_and_the_trace():
    # The point of the module: nobody else can call the AI without the cap and the trace.
    from pathlib import Path

    agent = Path(metered.__file__).parent
    callers = {
        path.name
        for path in agent.rglob("*.py")
        if path.name not in {"metered.py", "cap.py", "llm_trace.py"}
        and ("take_ai_call(" in path.read_text(encoding="utf-8") or "traced_reply(" in path.read_text(encoding="utf-8"))
    }
    assert callers == set()


# ---------------------------------------------------------------- tools (story 6.4)


def test_metered_reply_passes_tools_and_steps(slots, langfuse):
    seen = {}

    class ToolAI(RecordingAI):
        def reply(self, system, turns, timeout_seconds, **kwargs):
            seen.update(kwargs)
            return AIReply("Namaste!", 7, 2)

    spec = ToolSpec("list_services", "List the Services.", {"type": "object", "properties": {}})
    step = ToolStep(ToolCall("c1", "list_services", {}), "[]")
    deadline = time.monotonic() + 5.0
    metered_reply(
        ToolAI(), BUSINESS, "reply.v2", "system", TURNS, deadline, langfuse,
        tools=[spec], steps=[step], may_call_tools=False,
    )  # fmt: skip
    assert seen == {"tools": [spec], "steps": [step], "may_call_tools": False}
