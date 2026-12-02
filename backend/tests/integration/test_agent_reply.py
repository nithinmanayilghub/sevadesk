# The agent_reply job (story 6.1, AR-12, AR-23): the worker answers a Customer, once, and only
# while the Agent has the chat. reply.answer is called directly (it is what the worker runs);
# the last test runs the real worker function to check the trace.
import asyncio
import logging
import threading
import time
import uuid

import pytest
from opentelemetry import trace
from tests.integration.test_chat_poll import conversation_of
from tests.integration.test_inbox_reply import messages, take_over
from tests.integration.test_inbox_service import send

from app.core.jobs import job_context
from app.core.redis_client import get_redis
from app.core.tokens import new_token
from app.modules.agent import reply
from app.modules.agent.adapters.fake import FakeAI
from app.modules.agent.ai import AIFailed


class StubAI:
    """An AI that fails, or answers with fixed text."""

    model_id = "stub"

    def __init__(self, text: str | None = None):
        self.text = text

    def reply(self, system, turns, timeout_seconds):
        if self.text is None:
            raise AIFailed("APITimeoutError")
        return self.text


@pytest.fixture
def chat(sign_up_owner):
    """A Business with one visitor. chat.send(body) sends one Customer Message."""
    _, business_id = sign_up_owner()
    token = new_token()

    class Chat:
        def send(self, body: str) -> None:
            send(business_id, token, body)

        @property
        def conversation_id(self) -> uuid.UUID:
            return conversation_of(business_id).id

        def answer(self, seq: int, ai=None):
            return reply.answer(business_id, self.conversation_id, seq, ai or FakeAI())

        def agent_bodies(self) -> list[str]:
            return [m.body for m in messages(self.conversation_id) if m.author_type == "agent"]

    chat = Chat()
    chat.business_id = business_id
    return chat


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
    # not sit in a worker slot for up to 35 s (that would slow replies for EVERY Business).
    chat.send("one")
    chat.send("two")
    get_redis().lock(reply.lock_key(chat.business_id, chat.conversation_id), timeout=10).acquire()
    started = time.monotonic()
    assert chat.answer(1) is None  # seq 2 exists: the job for seq 2 answers both
    assert time.monotonic() - started < 2


def test_lock_busy_gives_up(chat, monkeypatch, caplog):
    chat.send("one")
    monkeypatch.setattr(reply, "LOCK_WAIT_SECONDS", 0.2)
    get_redis().lock(reply.lock_key(chat.business_id, chat.conversation_id), timeout=10).acquire()
    with caplog.at_level(logging.WARNING):
        assert chat.answer(1) is None
    assert any(r.getMessage() == "agent lock busy" for r in caplog.records)


@pytest.mark.parametrize("ai", [StubAI(None), StubAI(""), StubAI("   ")], ids=["fails", "empty", "blank"])
def test_ai_failure_or_blank_saves_nothing(chat, ai, caplog):
    chat.send("my phone is 9876543210")
    with caplog.at_level(logging.WARNING):
        assert chat.answer(1, ai) is None
    assert chat.agent_bodies() == []
    assert any(r.getMessage() == "agent reply failed" for r in caplog.records)
    assert "9876543210" not in caplog.text  # AD-13: no Customer text in logs


def test_worker_agent_reply_joins_the_trace(chat, spans, monkeypatch):
    from app import worker

    monkeypatch.setattr(worker, "get_ai", lambda: FakeAI())
    chat.send("one")
    with trace.get_tracer("test").start_as_current_span("request") as parent:
        payload = job_context()
    spans.clear()
    asyncio.run(
        worker.agent_reply(
            {}, business_id=str(chat.business_id), conversation_id=str(chat.conversation_id), seq=1, **payload
        )
    )
    job = [s for s in spans.finished() if s.name == "agent_reply"][0]
    assert job.context.trace_id == parent.get_span_context().trace_id
    assert chat.agent_bodies() == ["Fake reply: one"]
