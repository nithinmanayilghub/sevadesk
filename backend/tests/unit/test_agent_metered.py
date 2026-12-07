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
from app.modules.agent.metered import MIN_AI_SECONDS, NoAIReply, metered_reply, worst_input_tokens
from app.modules.agent.pricing import cost_micro_usd

BUSINESS = uuid.uuid4()
TURNS = [Turn("customer", "AC not cooling, call 98765 43210")]


class RecordingAI:
    """Records each call's time limit. Answers, or raises the given AIFailed."""

    model_id = "gpt-6-luna"  # a priced model, so the wallet sees real numbers
    max_output_tokens = 1024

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


class Wallet:
    """Stands in for the monthly wallet (cap.reserve_spend / settle_spend): records each call.
    autouse: no test in this file may reach a real Redis."""

    def __init__(self):
        self.reserved, self.settled, self.answer = [], [], True

    def reserve(self, micro_usd, month):
        self.reserved.append((micro_usd, month))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def settle(self, delta_micro_usd, month):
        self.settled.append((delta_micro_usd, month))


@pytest.fixture(autouse=True)
def wallet(monkeypatch):
    stub = Wallet()
    monkeypatch.setattr(cap, "reserve_spend", stub.reserve)
    monkeypatch.setattr(cap, "settle_spend", stub.settle)
    return stub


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
    assert "98765 43210" not in caplog.text


GUARDED_CALLS = ("take_ai_call(", "reserve_spend(", "settle_spend(", "traced_reply(")


def test_metered_reply_is_the_only_caller_of_the_cap_and_the_trace():
    # The point of the module: nobody else can call the AI without the cap and the trace.
    from pathlib import Path

    agent = Path(metered.__file__).parent
    callers = {
        path.name
        for path in agent.rglob("*.py")
        if path.name not in {"metered.py", "cap.py", "llm_trace.py"}
        and any(name in path.read_text(encoding="utf-8") for name in GUARDED_CALLS)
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


# ---------------------------------------------------------------- the monthly wallet (story 6.10)


def _reserve_for(system="You are the assistant.", turns=TURNS, steps=(), tools=()):
    return cost_micro_usd("gpt-6-luna", worst_input_tokens(system, turns, steps, tools), 1024)


def test_worst_input_counts_bytes():
    # A token is never smaller than one byte, so the UTF-8 byte count is a safe upper bound.
    # Devanagari letters are 3 bytes each.
    hindi = "नमस्ते" * 100
    assert worst_input_tokens(hindi, [], (), ()) >= len(hindi.encode()) + 1_000


def test_reserves_the_worst_case_then_settles_the_real_cost(slots, wallet, langfuse):
    _call(RecordingAI(), 5.0, langfuse)
    reserve = _reserve_for()
    assert [amount for amount, _ in wallet.reserved] == [reserve]
    # The reply used 7 in, 2 out: the wallet gets back what the call did not use.
    assert [amount for amount, _ in wallet.settled] == [cost_micro_usd("gpt-6-luna", 7, 2) - reserve]
    assert wallet.reserved[0][1] == wallet.settled[0][1] == cap.utc_month()


def test_settle_uses_the_reserve_month(slots, wallet, langfuse, monkeypatch):
    # A call that starts at 23:59:59 UTC on the 30th settles into the month it reserved from.
    months = iter(["2026-12", "2027-01"])
    monkeypatch.setattr(cap, "utc_month", lambda: next(months))
    _call(RecordingAI(), 5.0, langfuse)
    assert wallet.settled[0][1] == "2026-12"


def test_over_the_budget_makes_no_call(slots, wallet, langfuse):
    wallet.answer = False
    ai = RecordingAI()
    with pytest.raises(NoAIReply) as caught:
        _call(ai, 5.0, langfuse)
    assert caught.value.reason == "monthly_budget"
    assert ai.timeouts == []
    assert wallet.settled == []  # the wallet already gave the reserve back


def test_over_the_budget_still_uses_a_daily_slot(slots, wallet, langfuse):
    # Daily cap first: a budget refusal keeps its slot, like every other refused call.
    wallet.answer = False
    with pytest.raises(NoAIReply):
        _call(RecordingAI(), 5.0, langfuse)
    assert slots.taken == [BUSINESS]


def test_over_the_daily_cap_reserves_nothing(slots, wallet, langfuse):
    slots.answer = False
    with pytest.raises(NoAIReply):
        _call(RecordingAI(), 5.0, langfuse)
    assert wallet.reserved == []


def test_wallet_redis_down_fails_closed(slots, wallet, langfuse):
    # We cannot count, so we do not spend (NFR-7).
    wallet.answer = redis.exceptions.ConnectionError("down")
    ai = RecordingAI()
    with pytest.raises(NoAIReply) as caught:
        _call(ai, 5.0, langfuse)
    assert caught.value.reason == "cap_unavailable"
    assert ai.timeouts == []


def test_failed_call_settles_its_billed_tokens(slots, wallet, langfuse):
    # A refused reply is still billed (story 6.3): the wallet keeps exactly that cost.
    with pytest.raises(NoAIReply):
        _call(RecordingAI(error=AIFailed("refusal", 5, 3)), 5.0, langfuse)
    assert [amount for amount, _ in wallet.settled] == [cost_micro_usd("gpt-6-luna", 5, 3) - _reserve_for()]


def test_skipped_call_after_the_reserve_gives_it_back(slots, wallet, langfuse, monkeypatch):
    # Talking to Redis took the time: no call, so the whole reserve comes back.
    def slow_reserve(micro_usd, month):
        time.sleep(0.3)
        return wallet.reserve(micro_usd, month)

    monkeypatch.setattr(cap, "reserve_spend", slow_reserve)
    with pytest.raises(NoAIReply) as caught:
        _call(RecordingAI(), MIN_AI_SECONDS + 0.2, langfuse)
    assert caught.value.reason == "deadline"
    assert [amount for amount, _ in wallet.settled] == [-_reserve_for()]


def test_unexpected_error_keeps_the_reserve(slots, wallet, langfuse):
    # Not an AIFailed: we do not know what was billed, so the reserve stays counted (fail safe).
    with pytest.raises(RuntimeError):
        _call(RecordingAI(error=RuntimeError("bug")), 5.0, langfuse)
    assert wallet.settled == []


def test_settle_failure_still_returns_the_reply(slots, wallet, langfuse, monkeypatch, caplog):
    def down(delta_micro_usd, month):
        raise redis.exceptions.ConnectionError("down")

    monkeypatch.setattr(cap, "settle_spend", down)
    with caplog.at_level(logging.WARNING):
        assert _call(RecordingAI(), 5.0, langfuse).text == "Namaste!"
    assert [r.getMessage() for r in caplog.records].count("agent budget settle failed") == 1


def test_unknown_bill_keeps_the_reserve(slots, wallet, langfuse):
    # A timeout may still be billed, and we have no token counts: count the most (fail safe).
    with pytest.raises(NoAIReply) as caught:
        _call(RecordingAI(error=AIFailed("APITimeoutError", bill_unknown=True)), 5.0, langfuse)
    assert caught.value.reason == "ai_failed"
    assert wallet.settled == []


def test_settle_failure_logs_no_customer_text(slots, wallet, langfuse, monkeypatch, caplog):
    # AD-13: even when the error text quotes the Customer, the log line must not.
    phone = "+919876543210"

    def down(delta_micro_usd, month):
        raise redis.exceptions.ConnectionError(
            f"cannot reach Redis, user {phone}"
        )  # an error text that holds the phone

    monkeypatch.setattr(cap, "settle_spend", down)
    with caplog.at_level(logging.WARNING):
        _call(RecordingAI(), 5.0, langfuse)
    assert phone not in caplog.text
