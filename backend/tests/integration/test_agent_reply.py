# The agent_reply job (story 6.1, AR-12, AR-23): the worker answers a Customer, once, and only
# while the Agent has the chat. reply.answer is called directly (it is what the worker runs);
# the last test runs the real worker function to check the trace.
import asyncio
import logging
import threading
import time
from types import SimpleNamespace

import pytest
from opentelemetry import trace
from tests.integration.test_inbox_reply import messages, row, take_over

from app.core.jobs import job_context
from app.core.redis_client import get_redis
from app.modules.agent import metered, reply
from app.modules.agent.adapters.fake import FakeAI
from app.modules.agent.ai import AIFailed, AIReply


class StubAI:
    """An AI that fails, or answers with fixed text."""

    model_id = "stub"

    def __init__(self, text: str | None = None):
        self.text = text

    def reply(self, system, turns, timeout_seconds, **_):
        if self.text is None:
            raise AIFailed("APITimeoutError")
        return AIReply(self.text, 0, 0)


def test_reply_is_saved_and_labelled_agent(chat):
    chat.send("Fan not working")
    saved = chat.answer(1)
    assert saved is not None
    assert saved.author_type == "agent"  # the Chat Page labels it "SevaDesk assistant"
    assert saved.seq == 2
    assert chat.agent_bodies() == ["Fake reply: Fan not working"]


def test_handoff_during_job_saves_nothing(chat):
    # A team member takes over WHILE the AI is thinking (between the job's two transactions).
    chat.send("one")
    ai = FakeAI(on_reply=lambda: take_over(chat.business_id, chat.conversation_id))
    assert chat.answer(1, ai) is None
    assert chat.agent_bodies() == []  # FR-21: during a Handoff the Agent sends nothing


def test_newer_message_during_job_drops_reply(chat):
    chat.send("one")
    assert chat.answer(1, FakeAI(on_reply=lambda: chat.send("two"))) is None
    chat.answer(2)
    assert chat.agent_bodies() == ["Fake reply: one | two"]  # the newer job answers both


def test_two_messages_one_second_apart_get_one_reply(chat):
    # AR-23: real timing, real lock. Job A is slow; message 2 arrives 1 s into it.
    chat.send("one")
    a = threading.Thread(target=chat.answer, args=(1, FakeAI(delay_seconds=2)))
    a.start()
    time.sleep(1)
    chat.send("two")
    b = threading.Thread(target=chat.answer, args=(2,))  # waits for A's lock
    b.start()
    a.join()
    b.join()
    assert chat.agent_bodies() == ["Fake reply: one | two"]


def test_second_job_for_same_seq_saves_nothing(chat):
    # A retried or re-enqueued job: the database check is the guard, not the queue.
    chat.send("one")
    assert chat.answer(1) is not None
    assert chat.answer(1) is None
    assert len(chat.agent_bodies()) == 1


def test_waiter_gets_lock_after_dead_holder_ttl(chat):
    # A worker died holding the lock: its TTL frees it, and the waiting job still answers.
    chat.send("one")
    get_redis().lock(reply.lock_key(chat.business_id, chat.conversation_id), timeout=0.5).acquire()
    assert chat.answer(1) is not None


def test_superseded_job_does_not_wait_for_the_lock(chat):
    # Final review: a Customer sends many Messages fast. The older jobs must return at once,
    # not sit in a worker slot (that would slow replies for EVERY Business).
    chat.send("one")
    chat.send("two")
    get_redis().lock(reply.lock_key(chat.business_id, chat.conversation_id), timeout=10).acquire()
    started = time.monotonic()
    assert chat.answer(1) is None  # seq 2 exists: the job for seq 2 answers both
    assert time.monotonic() - started < 2
    assert system_bodies(chat) == []  # an old job never sends the fallback


# Story 6.2: when the Agent cannot answer, the Customer gets the FR-22 fallback and a person
# gets the chat. Each test checks the log line's reason (AD-13: never the Message text).


def system_bodies(chat) -> list[str]:
    return [m.body for m in messages(chat.conversation_id) if m.author_type == "system"]


def fallback_reasons(caplog) -> list[str]:
    return [r.reason for r in caplog.records if r.getMessage() == "agent fallback saved"]


def hold_lock(chat, seconds: float) -> None:
    # Another job holds this chat's lock (it is still working, or its worker died).
    get_redis().lock(reply.lock_key(chat.business_id, chat.conversation_id), timeout=seconds).acquire()


@pytest.mark.parametrize("ai", [StubAI(None), StubAI(""), StubAI("   ")], ids=["fails", "empty", "blank"])
def test_ai_failure_or_blank_sends_fallback(chat, ai, caplog):
    chat.send("my phone is 9876543210")
    with caplog.at_level(logging.WARNING):
        saved = chat.answer(1, ai)
    assert saved is not None and saved.author_type == "system"
    assert chat.agent_bodies() == []
    assert row(chat.conversation_id).state == "handoff"
    assert any(r.getMessage() == "agent reply failed" for r in caplog.records)
    assert fallback_reasons(caplog) == ["ai_failed"]
    assert "9876543210" not in caplog.text  # AD-13: no Customer text in logs


def test_ai_fails_but_newer_message_saves_no_fallback(chat):
    # The Customer wrote again during the failed AI call: the job for seq 2 owns the reply.
    chat.send("one")

    class SendThenFail:
        model_id = "stub"

        def reply(self, system, turns, timeout_seconds, **_):
            chat.send("two")
            raise AIFailed("APITimeoutError")

    assert chat.answer(1, SendThenFail()) is None
    assert system_bodies(chat) == []
    assert row(chat.conversation_id).state == "agent"


def test_lock_busy_sends_fallback(chat, monkeypatch, caplog):
    chat.send("one")
    monkeypatch.setattr(reply, "LOCK_WAIT_SECONDS", 0.3)
    hold_lock(chat, 10)
    with caplog.at_level(logging.WARNING):
        saved = chat.answer(1)
    assert saved is not None and saved.author_type == "system"
    assert any(r.getMessage() == "agent lock busy" for r in caplog.records)
    assert fallback_reasons(caplog) == ["lock_busy"]


def test_lock_wait_counts_from_job_start(chat, caplog):
    # The job already waited in the queue for the whole lock wait: it gives up at once.
    chat.send("one")
    hold_lock(chat, 10)
    started = time.monotonic()
    with caplog.at_level(logging.WARNING):
        saved = chat.answer(1, started=time.time() - reply.LOCK_WAIT_SECONDS)
    assert time.monotonic() - started < 1
    assert saved is not None and saved.author_type == "system"
    assert fallback_reasons(caplog) == ["lock_busy"]


def test_slow_ai_hits_deadline_and_falls_back(chat, monkeypatch, caplog):
    # The AI call gets only the time left in the turn, then stops.
    chat.send("one")
    monkeypatch.setattr(reply, "TURN_DEADLINE_SECONDS", 1.5)
    monkeypatch.setattr(metered, "MIN_AI_SECONDS", 0.1)
    started = time.monotonic()
    with caplog.at_level(logging.WARNING):
        saved = chat.answer(1, FakeAI(delay_seconds=5))
    assert time.monotonic() - started < 2.5
    assert saved is not None and saved.author_type == "system"
    assert fallback_reasons(caplog) == ["ai_failed"]


def test_no_time_left_skips_the_ai_call(chat, monkeypatch, caplog):
    # Less than MIN_AI_SECONDS left: calling the AI would only waste money.
    chat.send("one")
    monkeypatch.setattr(reply, "TURN_DEADLINE_SECONDS", 0.05)
    calls = []

    class Recording:
        model_id = "stub"

        def reply(self, system, turns, timeout_seconds, **_):
            calls.append(timeout_seconds)
            return AIReply("never", 0, 0)

    with caplog.at_level(logging.WARNING):
        saved = chat.answer(1, Recording())
    assert calls == []
    assert saved is not None and saved.author_type == "system"
    assert fallback_reasons(caplog) == ["deadline"]


def test_burst_with_slow_ai_gets_a_real_reply(chat, monkeypatch):
    # [G1] Job B waits for job A's lock, then still gets a FULL turn: one real reply, no fallback.
    monkeypatch.setattr(reply, "TURN_DEADLINE_SECONDS", 2)
    monkeypatch.setattr(reply, "LOCK_WAIT_SECONDS", 3)
    chat.send("one")
    a = threading.Thread(target=chat.answer, args=(1, FakeAI(delay_seconds=1.5)))
    a.start()
    time.sleep(1)
    chat.send("two")
    b = threading.Thread(target=chat.answer, args=(2, FakeAI(delay_seconds=1.5)))  # B is slow too
    b.start()
    a.join()
    b.join()
    assert chat.agent_bodies() == ["Fake reply: one | two"]
    assert system_bodies(chat) == []


def test_worker_agent_reply_joins_the_trace(chat, spans, monkeypatch):
    from app import worker

    monkeypatch.setattr(worker, "get_ai", lambda: FakeAI())
    chat.send("one")
    with trace.get_tracer("test").start_as_current_span("request") as parent:
        payload = job_context()
    spans.clear()
    now_ms = int(time.time() * 1000)
    ctx = {"job": SimpleNamespace(queued=now_ms, started=now_ms)}  # SAQ's job times are epoch ms
    asyncio.run(
        worker.agent_reply(
            ctx, business_id=str(chat.business_id), conversation_id=str(chat.conversation_id), seq=1, **payload
        )
    )
    job = [s for s in spans.finished() if s.name == "agent_reply"][0]
    assert job.context.trace_id == parent.get_span_context().trace_id
    assert chat.agent_bodies() == ["Fake reply: one"]


def test_worker_logs_queue_wait(chat, monkeypatch, caplog):
    # NFR-3: how long a job waited in the queue before a worker took it (no Message text).
    from app import worker

    monkeypatch.setattr(worker, "get_ai", lambda: FakeAI())
    chat.send("one")
    now_ms = int(time.time() * 1000)  # now, so the lock wait is not already used up
    ctx = {"job": SimpleNamespace(queued=now_ms - 250, started=now_ms)}
    with caplog.at_level(logging.INFO):
        asyncio.run(
            worker.agent_reply(ctx, business_id=str(chat.business_id), conversation_id=str(chat.conversation_id), seq=1)
        )
    [record] = [r for r in caplog.records if r.getMessage() == "agent job started"]
    assert (record.queue_wait_ms, record.seq) == (250, 1)
