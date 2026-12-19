# The code action runner (2026-12-07 refactor, AR-4, FR-21, FR-22; write gate 2026-12-09). A
# "code action" is a write the Agent's CODE makes during a turn: the save tool, accepting a quote,
# making a quote, and the Booking Request (all called from settle.py and tools.py). Each one runs
# here, the same way:
#   - in its own short transaction (AR-4): no AI call is waiting inside it,
#   - with a 2 s limit on waiting for a row lock: the whole turn has 15 s,
#   - with its failures turned into the turn's ending:
#       inbox ChatTaken (a person took the chat)     -> NoAIReply("hand_off", why="chat_taken")
#       a database error, or NotFound (deleted rows) -> NoAIReply("tool_failed"): the FR-22 copy
#
# The write gate (FR-21): the Agent writes only while it still has the chat, checked under the
# chat's row lock. Two entries, chosen by the lock order (AD-15: the capacity lock FIRST, the chat
# row last):
#   - run_write: a write with NO capacity lock. The gate runs here, before the write, so the
#     action cannot forget it.
#   - run_action: a read, or a write whose callee takes the capacity lock and then the gate itself
#     (bookings.create_request through its inbox callback; inbox.save_booking_details). Only the
#     callee knows when its capacity lock is taken, so only it can put the gate after it.
#     inbox.start_new_booking (issue #125) also runs here: it takes no capacity lock, but it
#     gates itself as its first step (the chat row lock), so the rule above still holds.
# No log line here holds an argument or a result (AD-13).
import uuid
from collections.abc import Callable

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_engine, set_lock_timeout
from app.core.errors import NotFound
from app.modules.agent.metered import NoAIReply
from app.modules.inbox import agent_chat
from app.modules.inbox.agent_chat import ChatTaken

LOCK_TIMEOUT_SECONDS = 2


def run_action[T](action: Callable[[Session], T]) -> T:
    """Run one code action in its own transaction and return its result. The caller is inside the
    chat's tenant_scope, with no transaction open. Use it for a read, or for a write whose callee
    runs the write gate itself (see the header); any other write goes through run_write.
    Raises NoAIReply on any failure: the transaction has already rolled back, so nothing was written."""
    try:
        with Session(get_engine()) as session, session.begin():
            set_lock_timeout(session, LOCK_TIMEOUT_SECONDS)
            return action(session)
    except ChatTaken:
        raise NoAIReply("hand_off", why="chat_taken") from None
    except SQLAlchemyError, NotFound:
        # No details: they could hold data (AD-13).
        raise NoAIReply("tool_failed") from None


def run_write[T](conversation_id: uuid.UUID, write: Callable[[Session], T]) -> T:
    """Run a write that takes no capacity lock, ONLY while the Agent still has the chat (FR-21):
    lock the chat's row and check it first, then write, in one transaction. Raises NoAIReply,
    like run_action ("hand_off" with why "chat_taken" when a person took the chat)."""

    def gated(session: Session) -> T:
        agent_chat.lock_chat_for_agent(session, conversation_id)
        return write(session)

    return run_action(gated)
