# The code action runner (2026-12-07 refactor, AR-4, FR-21, FR-22). A "code action" is a write the
# Agent's CODE makes during a turn: the save tool, accepting a quote, making a quote, and the
# Booking Request (all called from settle.py). Each one runs here, the same way:
#   - in its own short transaction (AR-4): no AI call is waiting inside it,
#   - with a 2 s limit on waiting for a row lock: the whole turn has 9 s,
#   - with its failures turned into the turn's ending:
#       inbox ChatTaken (a person took the chat)     -> NoAIReply("hand_off"): no reply is owed
#       a database error, or NotFound (deleted rows) -> NoAIReply("tool_failed"): the FR-22 copy
#
# Each action must call inbox_service.lock_chat_for_agent before it writes (FR-21). The action
# calls it, not the runner, because only the action knows the lock order: an action that takes the
# capacity lock must take it BEFORE the chat's row (AD-15), like the phone save does.
# No log line here holds an argument or a result (AD-13).
from collections.abc import Callable

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_engine, set_lock_timeout
from app.core.errors import NotFound
from app.modules.agent.metered import NoAIReply
from app.modules.inbox.service import ChatTaken

LOCK_TIMEOUT_SECONDS = 2


def run_action[T](action: Callable[[Session], T]) -> T:
    """Run one code action in its own transaction and return its result. The caller is inside the
    chat's tenant_scope, with no transaction open. Raises NoAIReply on any failure: the transaction
    has already rolled back, so the action wrote nothing."""
    try:
        with Session(get_engine()) as session, session.begin():
            set_lock_timeout(session, LOCK_TIMEOUT_SECONDS)
            return action(session)
    except ChatTaken:
        raise NoAIReply("hand_off") from None
    except SQLAlchemyError, NotFound:
        # No details: they could hold data (AD-13).
        raise NoAIReply("tool_failed") from None
