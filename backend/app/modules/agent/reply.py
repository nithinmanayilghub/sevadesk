# The Agent's reply job (story 6.1, AD-7, AR-12): the body of the worker's agent_reply.
#
# The steps, and why:
# 0. Quick check, no lock: a job whose Message is already superseded stops at once.
# 1. Take a Redis lock for this Conversation, so only ONE reply job runs per chat at a time.
#    A second job (a newer Customer Message) WAITS here until the first one ends.
# 2. Transaction 1: read the chat. inbox says None if this job must not answer (a person has
#    the chat, or a newer Customer Message exists, or it is already answered).
# 3. Call the AI with NO transaction open (AR-4): a slow AI must not hold a database connection.
# 4. Transaction 2: save the reply. inbox checks again under the row lock, because things may
#    have changed during step 3. If a newer Message came in, this reply is dropped: the newer
#    job answers ALL the Messages (AR-12). So close Messages get ONE reply.
#
# This function is an entry point, like a web request: it owns its transactions (AD-15).
import logging
import uuid

import redis
from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.redis_client import get_redis
from app.core.tenancy import tenant_scope
from app.modules.agent.ai import AIFailed, AIModel, Turn
from app.modules.agent.prompts import REPLY_PROMPT
from app.modules.business import service as business_service
from app.modules.inbox import service as inbox_service
from app.modules.inbox.schemas import MessageOut

logger = logging.getLogger(__name__)

# The lock frees itself after 30 s, so a worker that dies holding it blocks the chat for 30 s at most.
LOCK_TTL_SECONDS = 30
# A waiting job waits LONGER than the TTL: it always gets the lock once a dead holder's TTL
# ends. If it waited less, it could give up, and the holder would drop its reply because of
# the waiter's newer Message: nobody would answer. Read at call time, so tests can shorten it.
LOCK_WAIT_SECONDS = 35
# One agent turn's time budget (AR-12).
TURN_DEADLINE_SECONDS = 9.0


def lock_key(business_id: uuid.UUID, conversation_id: uuid.UUID) -> str:
    # Purpose first, then the Business (AD-3 key rule).
    return f"agent_lock:{business_id}:{conversation_id}"


def _turns(history: list[MessageOut]) -> list[Turn]:
    # The Customer on one side; the Agent, a team member, or the system on the other.
    return [Turn("customer" if m.author_type == "customer" else "business", m.body) for m in history]


def answer(business_id: uuid.UUID, conversation_id: uuid.UUID, seq: int, ai: AIModel) -> MessageOut | None:
    """Answer every Customer Message up to seq. Returns the saved reply, or None if nothing
    was saved (not owed, dropped, lock busy, or the AI failed). Logs never hold Message text."""
    # Step 0, no lock: is a reply still owed by THIS job? If a newer Customer Message exists,
    # stop now instead of waiting up to 35 s in a worker slot (slots are shared by every
    # Business). Safe: the newest job always waits, so somebody still answers.
    if not _still_owed(business_id, conversation_id, seq):
        return None
    lock = get_redis().lock(lock_key(business_id, conversation_id), timeout=LOCK_TTL_SECONDS)
    if not lock.acquire(blocking_timeout=LOCK_WAIT_SECONDS):
        logger.warning("agent lock busy", extra={"seq": seq})
        return None
    try:
        # One tenant scope for both transactions: the reply's version bump reads it (core/versions.py).
        with tenant_scope(business_id):
            return _answer_locked(conversation_id, seq, ai)
    finally:
        try:
            lock.release()
        except redis.exceptions.LockError:
            # The TTL ran out first (the job took over 30 s). Nothing to undo: the saves
            # are guarded by the database checks, not by the lock.
            logger.warning("agent lock expired before release", extra={"seq": seq})


def _still_owed(business_id: uuid.UUID, conversation_id: uuid.UUID, seq: int) -> bool:
    with tenant_scope(business_id), Session(get_engine()) as session, session.begin():
        return inbox_service.agent_history(session, conversation_id, seq) is not None


def _answer_locked(conversation_id: uuid.UUID, seq: int, ai: AIModel) -> MessageOut | None:
    # Transaction 1: read. Commits (and frees the connection) before the AI call.
    with Session(get_engine()) as session, session.begin():
        history = inbox_service.agent_history(session, conversation_id, seq)
        if history is None:
            return None  # not owed any more: no AI call, no cost
        system = REPLY_PROMPT.render(business_service.business_name(session))

    # No transaction open here (AR-4).
    try:
        text = ai.reply(system, _turns(history), timeout_seconds=TURN_DEADLINE_SECONDS).strip()
        if not text:
            raise AIFailed("blank reply")
    except AIFailed as error:
        # The error's class name only: a provider's text could quote the Customer (AD-13).
        # Story 6.2 adds the fallback message and the Handoff here.
        logger.warning("agent reply failed", extra={"error": str(error), "seq": seq})
        return None

    # Transaction 2: save, if still allowed. Checked again under the row lock.
    with Session(get_engine()) as session, session.begin():
        saved = inbox_service.save_agent_reply(session, conversation_id, seq, text)
    if saved is None:
        logger.info("agent reply dropped", extra={"seq": seq})
    return saved
