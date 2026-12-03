# The Agent's reply job (stories 6.1, 6.2, AD-7, AR-12): the body of the worker's agent_reply.
#
# The steps, and why:
# 0. Quick check, no lock: a job whose Message is already superseded stops at once.
# 1. Take a Redis lock for this Conversation, so only ONE reply job runs per chat at a time.
#    A second job (a newer Customer Message) WAITS here until the first one ends. The wait
#    ends LOCK_WAIT_SECONDS after the job STARTED (step 0 counts; time waiting in the queue does not).
# 2. Start the turn clock: TURN_DEADLINE_SECONDS from getting the lock (AR-12).
# 3. Transaction 1: read the chat. inbox says None if this job must not answer (a person has
#    the chat, or a newer Customer Message exists, or it is already answered).
# 4. Call the AI with NO transaction open (AR-4): a slow AI must not hold a database connection.
#    The AI gets only the time left in the turn.
# 5. Transaction 2: save the reply. inbox checks again under the row lock, because things may
#    have changed during step 4. If a newer Message came in, this reply is dropped: the newer
#    job answers ALL the Messages (AR-12). So close Messages get ONE reply.
#
# If the Agent cannot answer (the AI failed, the turn ran out, or the lock stayed busy), the
# Customer gets the FR-22 fallback and a person gets the chat (story 6.2). The fallback uses
# the same database check as a real reply, so it lands at most once, and never during a Handoff.
#
# This function is an entry point, like a web request: it owns its transactions (AD-15).
import logging
import time
import uuid

import redis
from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.redis_client import get_redis
from app.core.tenancy import tenant_scope
from app.modules.agent import cap
from app.modules.agent.ai import AIFailed, AIModel, Turn
from app.modules.agent.llm_trace import traced_reply
from app.modules.agent.prompts import REPLY_PROMPT
from app.modules.business import service as business_service
from app.modules.inbox import service as inbox_service
from app.modules.inbox.schemas import MessageOut

logger = logging.getLogger(__name__)

# The lock frees itself after 30 s, so a worker that dies holding it blocks the chat for 30 s at
# most. 30 s is above the longest job (10 s lock wait + 9 s turn), so a live job never loses it.
LOCK_TTL_SECONDS = 30
# How long a job waits for the lock, counted from when the job STARTED. A waiter that gives up
# writes the fallback (the holder will drop its reply, because the waiter's Message is newer),
# so nobody is left unanswered. The three values below are read at call time, so tests can
# shorten them.
LOCK_WAIT_SECONDS = 10.0
# One agent turn's time budget (AR-12), counted from getting the lock.
TURN_DEADLINE_SECONDS = 9.0
# With less time left than this, the AI call is skipped: it could not finish, and it costs money.
MIN_AI_SECONDS = 1.0


def lock_key(business_id: uuid.UUID, conversation_id: uuid.UUID) -> str:
    # Purpose first, then the Business (AD-3 key rule).
    return f"agent_lock:{business_id}:{conversation_id}"


def _turns(history: list[MessageOut]) -> list[Turn]:
    # The Customer on one side; the Agent, a team member, or the system on the other.
    return [Turn("customer" if m.author_type == "customer" else "business", m.body) for m in history]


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
    reason says why the Agent could not answer: ai_failed, deadline, lock_busy, guard,
    enqueue_lost, daily_cap, or cap_unavailable (inbox picks the copy for each). Safe to call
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
            return None  # not owed any more: no AI call, no cost
        system = REPLY_PROMPT.render(business_service.business_name(session))

    if turn_deadline - time.monotonic() < MIN_AI_SECONDS:
        return "deadline"  # too little time for a real answer: skip the AI call and its cost

    # The daily cap (story 6.3): count this call BEFORE making it. Checked after the deadline,
    # so a call we skip anyway does not use up a slot.
    try:
        allowed = cap.take_ai_call(business_id)
    except redis.exceptions.RedisError:
        # We cannot count, so we do not spend (fail closed, NFR-7). The Customer still gets an
        # answer at once: the FR-22 copy, and a person takes over.
        return "cap_unavailable"
    if not allowed:
        return "daily_cap"

    # Measured AFTER the cap check: talking to Redis can take up to 2 s.
    time_left = turn_deadline - time.monotonic()
    if time_left < MIN_AI_SECONDS:
        return "deadline"

    # No transaction open here (AR-4).
    try:
        # traced_reply raises AIFailed for blank text too, so text is never empty here.
        text = traced_reply(ai, REPLY_PROMPT.version, system, _turns(history), time_left).text.strip()
    except AIFailed as error:
        # The error's class name only: a provider's text could quote the Customer (AD-13).
        logger.warning("agent reply failed", extra={"error": str(error), "seq": seq})
        return "ai_failed"

    # Transaction 2: save, if still allowed. Checked again under the row lock.
    with Session(get_engine()) as session, session.begin():
        saved = inbox_service.save_agent_reply(session, conversation_id, seq, text)
    if saved is None:
        logger.info("agent reply dropped", extra={"seq": seq})
    return saved
