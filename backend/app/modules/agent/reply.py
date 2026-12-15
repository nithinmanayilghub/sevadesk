# The Agent's reply job (stories 6.1, 6.2, AD-7, AR-12): the body of the worker's agent_reply.
#
# The steps, and why:
# 0. Quick check, no lock: a job whose Message is already superseded stops at once.
# 1. Take a Redis lock for this Conversation, so only ONE reply job runs per chat at a time.
#    A second job (a newer Customer Message) WAITS here until the first one ends. The wait
#    ends LOCK_WAIT_SECONDS after the job STARTED (step 0 counts; time waiting in the queue does not).
# 2. Start the turn clock: TURN_DEADLINE_SECONDS from getting the lock (AR-12).
# 3. Transaction 1: read the chat. inbox says None if this job must not answer (a person has
#    the chat, or a newer Customer Message exists, or it is already answered). It also checks the
#    chat turn limit (story 6.10): too many Agent replies in 24 h = chat_limit, no AI call.
# 4. Call the AI with NO transaction open (AR-4): a slow AI must not hold a database connection.
#    turn.py runs the turn (story 6.11): act, then speak. 1 or 2 AI calls (each metered: time left,
#    daily cap, monthly wallet, trace) and at most one tool call, in its own short transaction.
# 5. Transaction 2: save the reply. inbox checks again under the row lock, because things may
#    have changed during step 4. If a newer Message came in, this reply is dropped: the newer
#    job answers ALL the Messages (AR-12). So close Messages get ONE reply.
#
# If the Agent cannot answer (the AI failed, the turn ran out, the lock stayed busy, or a cost
# limit stopped it), a person gets the chat (story 6.2). The Customer gets the FR-22 copy, or the
# Handoff copy for cost and guard reasons (inbox.service.HANDOFF_COPY_REASONS, story 6.10). The fallback uses
# the same database check as a real reply, so it lands at most once, and never during a Handoff.
#
# This function is an entry point, like a web request: it owns its transactions (AD-15).
import logging
import time
import uuid
from datetime import UTC, datetime, timedelta

import redis
from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.redis_client import get_redis
from app.core.tenancy import tenant_scope
from app.modules.agent.ai import AIModel
from app.modules.agent.context import read_facts
from app.modules.agent.metered import NoAIReply
from app.modules.agent.turn import TurnRecord, run_turn
from app.modules.inbox import service as inbox_service
from app.modules.inbox.schemas import MessageOut

logger = logging.getLogger(__name__)

# The lock frees itself after 40 s, so a worker that dies holding it blocks the chat for 40 s at
# most. 40 s is above the longest job (jobs.AGENT_REPLY_TIMEOUT_SECONDS), so a live job never loses
# it. The whole chain is tested in tests/unit/test_reply_timing.py.
LOCK_TTL_SECONDS = 40
# How long a job waits for the lock, counted from when the job STARTED. A waiter that gives up
# writes the fallback (the holder will drop its reply, because the waiter's Message is newer),
# so nobody is left unanswered. The three values below are read at call time, so tests can
# shorten them.
# Not shorter than one turn: a quick second message must outwait the first turn.
LOCK_WAIT_SECONDS = 15.0
# One agent turn's time budget (AR-12), counted from getting the lock. Was 9 s. Story 7.3 measured
# gpt-6-luna at 2.5-6 s per call, and a turn may need 2-3 calls, so 9 s turns often ran out of time
# and the Customer got the fallback (sprint change 2026-12-14). A slow reply beats a lost booking.
TURN_DEADLINE_SECONDS = 15.0
# The chat turn limit (story 6.10, NFR-7): at most this many Agent replies per chat in 24 h. A
# full booking chat needs about 10-15; more means a loop or abuse. Over it, a person takes over
# (chat_limit), with no AI call. The per-chat send rate limit stays as well.
MAX_AGENT_REPLIES_PER_CHAT = 40
CHAT_LIMIT_WINDOW = timedelta(hours=24)


def lock_key(business_id: uuid.UUID, conversation_id: uuid.UUID) -> str:
    # Purpose first, then the Business (AD-3 key rule).
    return f"agent_lock:{business_id}:{conversation_id}"


def answer(
    business_id: uuid.UUID, conversation_id: uuid.UUID, seq: int, ai: AIModel, job_started_at: float
) -> MessageOut | None:
    """Answer every Customer Message up to seq. job_started_at is when the job started (epoch
    seconds). Returns the saved reply, the saved fallback, or None (not owed, or dropped for a
    newer Message). Logs never hold Message text (AD-13)."""
    # Step 0, no lock: is a reply still owed by THIS job? If a newer Customer Message exists,
    # stop now instead of waiting in a worker slot (slots are shared by every Business).
    # Safe: the newest job always waits, so somebody still answers.
    if not _still_owed(business_id, conversation_id, seq):
        return None
    lock = get_redis().lock(lock_key(business_id, conversation_id), timeout=LOCK_TTL_SECONDS)
    wait = max(0.0, job_started_at + LOCK_WAIT_SECONDS - time.time())
    if not lock.acquire(blocking_timeout=wait):
        logger.warning("agent lock busy", extra={"seq": seq})
        return fallback_if_still_owed(business_id, conversation_id, seq, "lock_busy")
    try:
        turn_deadline = time.monotonic() + TURN_DEADLINE_SECONDS
        # One tenant scope for both transactions: the reply's version bump reads it (core/versions.py).
        with tenant_scope(business_id):
            outcome = _answer_locked(business_id, conversation_id, seq, ai, turn_deadline)
        if isinstance(outcome, str):  # a fallback reason: the Agent could not answer
            # Still holding the lock: no other job for this chat runs while the fallback saves.
            return fallback_if_still_owed(business_id, conversation_id, seq, outcome)
        return outcome
    finally:
        try:
            lock.release()
        except redis.exceptions.LockError:
            # The TTL ran out first. Nothing to undo: the saves are guarded by the database
            # checks, not by the lock.
            logger.warning("agent lock expired before release", extra={"seq": seq})


def fallback_if_still_owed(
    business_id: uuid.UUID, conversation_id: uuid.UUID, seq: int, reason: str
) -> MessageOut | None:
    """Save the FR-22 fallback and start a Handoff, if a reply for seq is still owed.
    reason says why the Agent could not answer: ai_failed, tool_failed, deadline, lock_busy, guard,
    enqueue_lost, cap_unavailable, daily_cap, monthly_budget, or chat_limit (inbox picks the copy
    for each). Safe to call
    twice: the second call saves nothing. inbox writes the log line and the trace event. This
    function only owns the transaction (AD-15)."""
    with tenant_scope(business_id), Session(get_engine()) as session, session.begin():
        return inbox_service.save_fallback_reply(session, conversation_id, seq, reason)


def _still_owed(business_id: uuid.UUID, conversation_id: uuid.UUID, seq: int) -> bool:
    with tenant_scope(business_id), Session(get_engine()) as session, session.begin():
        return inbox_service.agent_history(session, conversation_id, seq) is not None


def _answer_locked(
    business_id: uuid.UUID, conversation_id: uuid.UUID, seq: int, ai: AIModel, turn_deadline: float
) -> MessageOut | str | None:
    """Returns the saved reply, None (not owed / dropped), or a fallback reason (a str)."""
    # Transaction 1: read. Commits (and frees the connection) before the AI call.
    with Session(get_engine()) as session, session.begin():
        history = inbox_service.agent_history(session, conversation_id, seq)
        if history is None:
            return None  # not owed any more: no AI call, no cost, no turn
        # The facts (story 6.11): history, missing details, Services, open days. All read now, so
        # the AI needs no tool call to learn them.
        facts = read_facts(session, conversation_id, history)
        # Checked once per turn, before any AI call: an over-long chat costs nothing more.
        since = datetime.now(UTC) - CHAT_LIMIT_WINDOW
        over_limit = inbox_service.agent_replies_since(session, conversation_id, since) >= MAX_AGENT_REPLIES_PER_CHAT

    step = facts.flow.step
    record = TurnRecord(step_before=step, step_after=step)
    if over_limit:
        return _turn_finished(record, "chat_limit")

    # No transaction open here (AR-4). The turn makes 1 or 2 AI calls (act, then speak; each one
    # metered: time left, daily cap, monthly wallet, trace) and at most one tool call (its own short
    # transaction).
    try:
        result = run_turn(ai, business_id, conversation_id, facts, turn_deadline, record)
    except NoAIReply as no_reply:
        # The Customer gets the FR-22 or Handoff copy at once, and a person takes over.
        record.handoff_reason = no_reply.why  # why a hand-off happened (Story 6.7); None for other reasons
        return _turn_finished(record, no_reply.reason)

    # Transaction 2: save, if still allowed. Checked again under the row lock.
    with Session(get_engine()) as session, session.begin():
        saved = inbox_service.save_agent_reply(session, conversation_id, seq, result.text, result.actions)
    if saved is None:
        logger.info("agent reply dropped", extra={"seq": seq})
    _turn_finished(record, "replied" if saved is not None else "dropped")
    return saved


def _turn_finished[T](record: TurnRecord, outcome: T) -> T:
    """Write the one "agent turn finished" log line (story 6.11, AR-11, AR-17), then pass outcome
    on. Names and numbers only: never Message text or personal data (AD-13). Langfuse holds each
    AI call; Loki keeps this line, so one query shows how turns end and what they cost.
    outcome: "replied", "dropped", or the fallback reason."""
    logger.info(
        "agent turn finished",
        extra={
            "step_before": record.step_before,
            "step_after": record.step_after,
            "tool": record.tool,
            "ai_calls": record.ai_calls,
            "cost_usd": record.cost_micro_usd / 1_000_000,
            "outcome": outcome,
            "handoff_reason": record.handoff_reason,
            "post_check": record.post_check,
        },
    )
    return outcome
