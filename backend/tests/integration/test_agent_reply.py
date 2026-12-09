# The agent_reply job (story 6.1, AR-12, AR-23): the worker answers a Customer, once, and only
# while the Agent has the chat. reply.answer is called directly (it is what the worker runs);
# the last test runs the real worker function to check the trace.
import asyncio
import logging
import threading
import time
import uuid
from types import SimpleNamespace

import pytest
from opentelemetry import trace
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from tests.integration.test_inbox_reply import messages, row, take_over

from app.core.db import get_engine
from app.core.errors import NotFound
from app.core.jobs import job_context
from app.core.redis_client import get_redis
from app.core.tenancy import tenant_scope
from app.modules.agent import cap, metered, reply, turn
from app.modules.agent.adapters.fake import FakeAI
from app.modules.agent.ai import AIFailed, AIReply, ToolCall
from app.modules.business.models import Service
from app.modules.inbox import service as inbox_service
from app.modules.inbox.schemas import BookingDetailsIn
from app.modules.inbox.service import HANDOFF_STARTED_TEXT


class StubAI:
    """An AI that fails, or answers with fixed text."""

    model_id = "stub"
    max_output_tokens = 0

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
        max_output_tokens = 0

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
        max_output_tokens = 0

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


# ---------------------------------------------------------------- act, then speak (stories 6.4, 6.11)
# FakeAI(script=[...]) asks for the scripted tool call while tools are on; then it answers with text.
# A turn: AI call 1 (may ask for one tool) -> code runs it -> AI call 2 (tools off) writes the reply.


class RecordingAI(FakeAI):
    """A FakeAI that remembers, for each call, whether tools were allowed, and which were offered."""

    def __init__(self, script=()):
        super().__init__(script=script)
        self.may_call_tools: list[bool] = []
        self.offered: list[list[str]] = []

    def reply(self, system, turns, timeout_seconds, tools=(), steps=(), may_call_tools=True):
        self.may_call_tools.append(may_call_tools)
        self.offered.append([tool.name for tool in tools])
        return super().reply(system, turns, timeout_seconds, tools, steps, may_call_tools)


def add_service(business_id, name: str = "AC repair") -> str:
    """One active Service, written straight to the database. Returns its id as text."""
    service_id = uuid.uuid7()
    service = Service(
        id=service_id, business_id=business_id, name=name, duration_minutes=60, price_paise=49900, is_active=True
    )
    with Session(get_engine()) as session, session.begin():
        session.add(service)
    return str(service_id)


def save_all_details(chat) -> None:
    """All five booking details saved before the turn: the chat's step is price."""
    details = BookingDetailsIn(
        name="Asha",
        phone="98765 43210",
        address="Flat 4",
        problem="Fan noise",
        service_id=add_service(chat.business_id),
    )
    with tenant_scope(chat.business_id), Session(get_engine()) as session, session.begin():
        inbox_service.save_booking_details(session, chat.conversation_id, details)


SAVE_NAME = ToolCall("c1", "save_booking_details", {"name": "Asha"})


def test_agent_saves_details_through_a_tool(chat):
    # Behaviour: the AI asks for save_booking_details; the details are stored; then it replies.
    chat.send("I am Asha, 98765 43210")
    ai = FakeAI(script=[ToolCall("c1", "save_booking_details", {"name": "Asha", "phone": "98765 43210"})])
    chat.answer(1, ai)
    assert chat.agent_bodies() == ["Fake reply: I am Asha, ##### #####"]
    assert row(chat.conversation_id).name == "Asha"


def test_service_question_carries_chips(chat):
    # Behaviour: while the Service is missing, CODE puts one Service button on the reply (UX-DR9).
    service_id = add_service(chat.business_id)
    chat.send("Need a repair")
    chat.answer(1)
    reply_row = messages(chat.conversation_id)[-1]
    assert reply_row.author_type == "agent"
    assert reply_row.actions == [{"type": "service", "service_id": service_id, "label": "AC repair"}]


def test_no_services_means_no_chips(chat):
    chat.send("Need a repair")
    chat.answer(1)
    assert messages(chat.conversation_id)[-1].actions == []


def test_service_saved_this_turn_has_no_chips(chat):
    # Behaviour: the chips ask "which Service?"; saved in this turn, so none go out.
    service_id = add_service(chat.business_id)
    chat.send("Asha, AC repair please")
    chat.answer(1, FakeAI(script=[ToolCall("c1", "save_booking_details", {"name": "Asha", "service_id": service_id})]))
    reply_row = messages(chat.conversation_id)[-1]
    assert reply_row.author_type == "agent"
    assert reply_row.actions == []


def test_second_call_has_tools_off(chat):
    # Behaviour: act, then speak. At most one tool call; the 2nd AI call must answer with text.
    chat.send("Hi")
    ai = RecordingAI(script=[SAVE_NAME, SAVE_NAME])
    chat.answer(1, ai)
    assert ai.may_call_tools == [True, False]
    assert chat.agent_bodies() == ["Fake reply: Hi"]


def test_turn_without_a_tool_is_one_call(chat):
    chat.send("Hi")
    ai = RecordingAI()
    chat.answer(1, ai)
    assert ai.may_call_tools == [True]


def test_act_offers_only_the_step_tools(chat):
    # Behaviour: at step price the AI may only hand off (AR-13).
    chat.send("Hi")
    save_all_details(chat)
    ai = RecordingAI()
    chat.answer(1, ai)
    assert ai.offered == [["hand_off"]]


def test_collect_offers_save_and_hand_off(chat):
    chat.send("Hi")
    ai = RecordingAI()
    chat.answer(1, ai)
    assert ai.offered == [["save_booking_details", "hand_off"]]


def test_hand_off_tool_gives_handoff_copy(chat, caplog):
    # Behaviour: the AI asks for a person: code sends the Handoff copy, a person takes over, one AI call.
    chat.send("I want to talk to a person")
    ai = RecordingAI(script=[ToolCall("c1", "hand_off", {"reason": "asked_for_person"})])
    with caplog.at_level(logging.INFO):  # a hand-off logs INFO, not WARNING (Story 6.7)
        saved = chat.answer(1, ai)
    assert saved is not None and (saved.author_type, saved.body) == ("system", HANDOFF_STARTED_TEXT)
    assert row(chat.conversation_id).state == "handoff"
    assert ai.may_call_tools == [True]
    assert fallback_reasons(caplog) == ["hand_off"]


def test_low_time_forces_final_call_without_tools(chat, monkeypatch):
    # Behaviour: with too little time left for a tool round, the first call has tools off (R4).
    monkeypatch.setattr(turn, "FINAL_RESERVE_SECONDS", reply.TURN_DEADLINE_SECONDS + 1)
    chat.send("Hi")
    ai = RecordingAI(script=[SAVE_NAME])
    chat.answer(1, ai)
    assert ai.may_call_tools == [False]
    assert chat.agent_bodies() == ["Fake reply: Hi"]


def test_tool_call_when_tools_off_falls_back(chat, monkeypatch):
    # Behaviour: an AI that asks for a tool when tools are off gets no reply saved: FR-22 + Handoff.
    class AlwaysTool(FakeAI):
        def reply(self, system, turns, timeout_seconds, tools=(), steps=(), may_call_tools=True):
            if not may_call_tools:
                raise AIFailed("tool call not allowed")
            return AIReply("", 1, 0, tool_call=SAVE_NAME)

    chat.send("Hi")
    saved = chat.answer(1, AlwaysTool())
    assert saved is not None and saved.author_type == "system"
    assert row(chat.conversation_id).state == "handoff"


def test_tool_database_error_falls_back(chat, monkeypatch, caplog):
    # Behaviour: a database error in a tool (e.g. a lock wait over 2 s) gives FR-22 at once (R4).
    def broken(*_):
        raise OperationalError("SET LOCAL", {}, Exception("lock timeout"))

    monkeypatch.setattr(inbox_service, "save_booking_details", broken)
    chat.send("Hi")
    with caplog.at_level(logging.WARNING):
        saved = chat.answer(1, FakeAI(script=[SAVE_NAME]))
    assert saved is not None and saved.author_type == "system"
    assert fallback_reasons(caplog) == ["tool_failed"]


def test_each_ai_call_in_the_turn_counts_against_the_cap(chat):
    # Behaviour: 1 tool call + the reply = 2 AI calls = 2 slots of the daily cap (NFR-7).
    chat.send("Hi")
    chat.answer(1, FakeAI(script=[SAVE_NAME]))
    assert int(get_redis().get(cap.cap_key(chat.business_id, cap.utc_today()))) == 2


def test_tool_not_found_falls_back(chat, monkeypatch, caplog):
    # Behaviour: a tool that finds the chat gone (the Owner deleted the Customer mid-turn) ends the
    # turn cleanly with the FR-22 path, not an unhandled error.
    def gone(*_):
        raise NotFound()

    monkeypatch.setattr(inbox_service, "save_booking_details", gone)
    chat.send("Hi")
    with caplog.at_level(logging.WARNING):
        chat.answer(1, FakeAI(script=[SAVE_NAME]))
    assert fallback_reasons(caplog) == ["tool_failed"]


def test_turn_stops_a_tool_call_when_tools_are_off(chat, monkeypatch):
    # Behaviour: the one-tool-call limit holds in the turn itself, even with an adapter that does
    # not refuse a tool call when tools are off.
    ran: list[str] = []

    class NoGuard(FakeAI):
        def reply(self, system, turns, timeout_seconds, tools=(), steps=(), may_call_tools=True):
            return AIReply("", 1, 0, tool_call=ToolCall(f"c{len(steps)}", "save_booking_details", {"name": "A"}))

    real_run_tool = turn.run_tool
    monkeypatch.setattr(turn, "run_tool", lambda *a: ran.append("tool") or real_run_tool(*a))
    chat.send("Hi")
    saved = chat.answer(1, NoGuard())
    assert saved is not None and saved.author_type == "system"
    assert len(ran) == 1


# ---------------------------------------------------------------- the turn log line (story 6.11)


def turn_lines(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.getMessage() == "agent turn finished"]


def turn_fields(record: logging.LogRecord) -> tuple:
    return (record.step_before, record.step_after, record.tool, record.ai_calls, record.outcome)


def test_turn_log_line_after_a_tool_turn(chat, caplog):
    # Behaviour: one line per turn with the steps, the tool, the AI calls, the cost, the outcome.
    chat.send("I am Asha")
    with caplog.at_level(logging.INFO):
        chat.answer(1, FakeAI(script=[SAVE_NAME]))
    [line] = turn_lines(caplog)
    assert turn_fields(line) == ("collect", "collect", "save_booking_details", 2, "replied")
    assert line.cost_usd == 0  # the fake AI costs nothing


def test_turn_log_line_on_fallback(chat, caplog):
    chat.send("Hi")
    with caplog.at_level(logging.INFO):
        chat.answer(1, StubAI())  # fails
    [line] = turn_lines(caplog)
    assert turn_fields(line) == ("collect", "collect", None, 0, "ai_failed")


def test_turn_log_line_on_chat_limit(chat, caplog, monkeypatch):
    monkeypatch.setattr(reply, "MAX_AGENT_REPLIES_PER_CHAT", 0)
    chat.send("Hi")
    with caplog.at_level(logging.INFO):
        chat.answer(1)
    [line] = turn_lines(caplog)
    assert (line.ai_calls, line.outcome) == (0, "chat_limit")


def test_turn_log_line_when_dropped(chat, caplog):
    # A newer Message came in during the AI call: this job's reply is dropped.
    chat.send("Hi")
    with caplog.at_level(logging.INFO):
        chat.answer(1, FakeAI(on_reply=lambda: chat.send("Hello?")))
    [line] = turn_lines(caplog)
    assert line.outcome == "dropped"


def test_turn_log_has_no_customer_text(chat, caplog):
    # Behaviour: never Message text or personal data in the turn line (AD-13).
    chat.send("I am Zorawar, 98765 43210")
    with caplog.at_level(logging.INFO):
        chat.answer(1, FakeAI(script=[ToolCall("c1", "save_booking_details", {"name": "Zorawar"})]))
    [line] = turn_lines(caplog)
    assert "Zorawar" not in str(line.__dict__)
    # Look for the whole phone, as typed and as stored. "98765" alone also matches a random
    # thread id in the log record (CI failed on thread 131598765761024).
    for phone in ("98765 43210", "9876543210"):
        assert phone not in str(line.__dict__)


# ---------------------------------------------------------------- review fixes (story 6.11)


def test_stop_result_ends_the_turn_without_a_second_call(chat, caplog):
    # Regression: a person takes the chat during AI call 1, then the AI asks to save. The save
    # answers "stop". The turn must end there: no paid speak call, and the step stays collect.
    chat.send("I am Asha")
    ai = RecordingAI(script=[SAVE_NAME])
    ai.on_reply = lambda: take_over(chat.business_id, chat.conversation_id) if not ai.may_call_tools[1:] else None
    with caplog.at_level(logging.INFO):
        saved = chat.answer(1, ai)
    assert saved is None  # a person has the chat: nothing from the Agent
    assert ai.may_call_tools == [True]
    [line] = turn_lines(caplog)
    assert (line.step_after, line.ai_calls) == ("collect", 1)
    assert row(chat.conversation_id).name is None


def test_tool_not_allowed_in_the_turn_still_gets_a_reply(chat):
    # Behaviour: at step price the AI asks to save; the wrong call is an error result, and the
    # speak call still answers (only hand_off is offered on both calls).
    chat.send("My new phone is 98765 43210")
    save_all_details(chat)
    ai = RecordingAI(script=[ToolCall("c1", "save_booking_details", {"phone": "91234 56789"})])
    chat.answer(1, ai)
    assert ai.may_call_tools == [True, False]
    assert ai.offered == [["hand_off"], ["hand_off"]]
    assert chat.agent_bodies() == ["Fake reply: My new phone is ##### #####"]


def test_turn_log_hides_a_made_up_tool_name(chat, caplog):
    # Regression: a tool name the AI made up never reaches the logs (AD-13).
    chat.send("Hi")
    ai = FakeAI(script=[ToolCall("c1", "Fake Tool", {})])
    with caplog.at_level(logging.INFO):
        chat.answer(1, ai)
    [line] = turn_lines(caplog)
    assert line.tool == "unknown"
    assert line.outcome == "replied"
