# The FR-22 fallback (story 6.2, AR-12, AR-15): when the Agent cannot answer, the Customer gets
# "We got your message. The team will reply soon." and the chat goes to a person (Handoff).
# One inbox function writes it, under the same check as a real reply, so it lands at most once.
import asyncio
import logging
import uuid

import pytest
from opentelemetry import trace
from sqlalchemy.orm import Session
from tests.integration.test_chat_messages import post
from tests.integration.test_chat_poll import conversation_of, poll
from tests.integration.test_inbox_reply import messages, row, take_over
from tests.integration.test_tenant_isolation import _setup

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.inbox import service

FR22 = "We got your message. The team will reply soon."


def fallback(chat, seq: int, reason: str = "ai_failed"):
    """Run save_fallback_reply in its own transaction, as the worker does."""
    with tenant_scope(chat.business_id), Session(get_engine()) as session, session.begin():
        return service.save_fallback_reply(session, chat.conversation_id, seq, reason)


def system_bodies(conversation_id: uuid.UUID) -> list[str]:
    return [m.body for m in messages(conversation_id) if m.author_type == "system"]


def test_fallback_saves_fr22_message_and_starts_handoff(chat):
    # Behaviour: the fallback is a system Message with the FR-22 text, and a person gets the chat.
    chat.send("one")
    saved = fallback(chat, 1)
    assert saved is not None
    assert (saved.author_type, saved.body, saved.lang, saved.seq) == ("system", FR22, "en", 2)
    assert row(chat.conversation_id).state == "handoff"


def test_fallback_during_handoff_saves_nothing(chat):
    # Behaviour: a person already has the chat, so the bot side sends nothing (FR-21).
    chat.send("one")
    take_over(chat.business_id, chat.conversation_id)
    assert fallback(chat, 1) is None
    assert system_bodies(chat.conversation_id) == []


def test_second_fallback_saves_nothing(chat):
    # Behaviour: the job and the guard may both try; only ONE FR-22 Message lands.
    chat.send("one")
    assert fallback(chat, 1) is not None
    assert fallback(chat, 1) is None
    assert system_bodies(chat.conversation_id) == [FR22]


def test_fallback_for_old_seq_saves_nothing(chat):
    # Behaviour: a newer Customer Message exists, so its own job (and guard) answers it.
    chat.send("one")
    chat.send("two")
    assert fallback(chat, 1) is None
    assert row(chat.conversation_id).state == "agent"


def test_poll_after_fallback_stops_still_working(make_client, sign_up_owner):
    # Behaviour: the Chat Page's poll sees the FR-22 Message, Handoff, and no reply pending,
    # so "Still working…" goes away.
    owner, business_id = sign_up_owner()
    slug = _setup(owner)["chat_slug"]
    customer = make_client()
    post(customer, slug, "one")
    conversation_id = conversation_of(business_id).id
    with tenant_scope(business_id), Session(get_engine()) as session, session.begin():
        assert service.save_fallback_reply(session, conversation_id, 1, "ai_failed") is not None
    answer = poll(customer, slug)
    assert answer["snapshot"] == {
        "conversation_state": "handoff",
        "reply_pending": False,
        "booking_state": None,
        "booking_expires_at": None,
    }
    assert [(m["author_type"], m["body"]) for m in answer["messages"]][-1] == ("system", FR22)


def run_guard(chat, seq: int) -> None:
    """Run the worker's guard job, as SAQ would 25 s after the enqueue."""
    from app import worker

    assert worker.agent_reply_guard in worker.settings["functions"]  # the worker knows the job
    asyncio.run(
        worker.agent_reply_guard(
            {}, business_id=str(chat.business_id), conversation_id=str(chat.conversation_id), seq=seq
        )
    )


def test_guard_sends_fallback_when_job_never_ran(chat, caplog):
    # The crash case: the worker died, so agent_reply never saved anything. The guard answers.
    chat.send("one")
    with caplog.at_level(logging.WARNING):
        run_guard(chat, 1)
    assert system_bodies(chat.conversation_id) == [FR22]
    assert row(chat.conversation_id).state == "handoff"
    assert [r.reason for r in caplog.records if r.getMessage() == "agent fallback saved"] == ["guard"]


def test_guard_after_reply_saves_nothing(chat):
    # The normal case: the Agent already answered, so the guard does nothing.
    chat.send("one")
    assert chat.answer(1) is not None
    run_guard(chat, 1)
    assert system_bodies(chat.conversation_id) == []
    assert row(chat.conversation_id).state == "agent"


def test_worker_has_a_thread_per_job_slot():
    # Final review: every job runs its blocking work in a thread. Python's default pool has
    # only cpu + 4 threads (5 on one CPU), but SAQ runs up to `concurrency` jobs at once. With
    # too few threads, the guard waits for a thread and can miss the 30 s promise.
    from app import worker

    async def pool_size() -> int:
        worker.use_job_threads()
        return asyncio.get_running_loop()._default_executor._max_workers

    assert asyncio.run(pool_size()) >= 2 * worker.settings["concurrency"]


@pytest.mark.parametrize("reason", ["ai_failed", "deadline", "lock_busy", "guard", "enqueue_lost"])
def test_fallback_logs_and_traces_its_reason(chat, reason, caplog, spans):
    # One definition for every caller: the log line and the trace event carry the reason (DoD),
    # and never the Message text (AD-13).
    chat.send("my phone is 9876543210")
    spans.clear()
    with caplog.at_level(logging.WARNING), trace.get_tracer("test").start_as_current_span("job"):
        assert fallback(chat, 1, reason) is not None
    assert [r.reason for r in caplog.records if r.getMessage() == "agent fallback saved"] == [reason]
    events = [e for s in spans.finished() for e in s.events if e.name == "agent.fallback"]
    assert [e.attributes["reason"] for e in events] == [reason]
    assert "9876543210" not in caplog.text


def test_fallback_not_saved_logs_nothing(chat, caplog):
    # A fallback that is not owed (already answered) is not a fallback: no log line.
    chat.send("one")
    assert fallback(chat, 1) is not None
    caplog.clear()  # only the second call's records count
    with caplog.at_level(logging.WARNING):
        assert fallback(chat, 1, "guard") is None
    assert not any(r.getMessage() == "agent fallback saved" for r in caplog.records)


# ---------------------------------------------------------------- reason -> copy (story 6.10)
# Budget and guard reasons mean "a person will reply": the Handoff copy. Every other reason is a
# failure the Customer should hear about plainly: the FR-22 copy.


@pytest.mark.parametrize(
    ("reason", "body"),
    [
        ("daily_cap", service.HANDOFF_STARTED_TEXT),
        ("monthly_budget", service.HANDOFF_STARTED_TEXT),
        ("chat_limit", service.HANDOFF_STARTED_TEXT),
        ("guardrail", service.HANDOFF_STARTED_TEXT),
        ("ai_failed", FR22),
        ("deadline", FR22),
        ("cap_unavailable", FR22),
    ],
)
def test_reason_picks_the_copy(chat, reason, body):
    chat.send("one")
    assert fallback(chat, 1, reason).body == body
