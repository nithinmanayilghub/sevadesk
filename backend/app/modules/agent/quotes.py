# The Price quote in a turn (Story 6.5, AR-13): CODE makes it and accepts it, never the AI.
#
# settle_quote runs before AI call 1, and again after a save that completed the details:
#   1. A tap on Accept counts only for the chat's CURRENT open quote (the one the flow holds).
#      A tap on an expired quote, or on a quote for another Service, accepts nothing.
#   2. At step price with no open quote (none yet, or the old one expired): make one.
# Each write runs in its own short transaction, like a tool call (AR-4): no AI call is waiting
# inside it. A database error (e.g. a lock wait over 2 s) or NotFound (the Service was turned off,
# or the chat deleted, mid-turn) goes up to run_turn, which ends the turn with tool_failed.
# No log line and no trace note here holds a Price or a quote id (AD-13).
import uuid

from sqlalchemy.orm import Session

from app.core.db import get_engine, set_lock_timeout
from app.core.errors import NotFound
from app.modules.agent.flow import BookingFlow
from app.modules.bookings import service as bookings_service
from app.modules.bookings.schemas import QuoteOut
from app.modules.inbox import service as inbox_service


def settle_quote(conversation_id: uuid.UUID, flow: BookingFlow, tapped_quote_id: uuid.UUID | None) -> BookingFlow:
    """The flow after code acted on the quote: a tapped accept, then a new quote if one is needed.
    The caller is inside the chat's tenant_scope, with no transaction open."""
    quote = flow.quote
    if flow.step == "price" and quote is not None and tapped_quote_id == quote.quote_id:
        flow = flow.with_quote(_accept(conversation_id, quote))
    if flow.step == "price" and flow.quote is None:
        flow = flow.with_quote(_make_quote(conversation_id))
    return flow


def _accept(conversation_id: uuid.UUID, quote: QuoteOut) -> QuoteOut | None:
    """Accept this quote. Returns the quote as it is now: accepted, or None when it expired in
    between (the guarded UPDATE in bookings refuses it, and then there is no open quote)."""
    with Session(get_engine()) as session, session.begin():
        set_lock_timeout(session, 2)  # the turn has 9 s in all
        bookings_service.accept_quote(session, conversation_id, quote.quote_id)
        return bookings_service.current_quote(session, conversation_id, quote.service_id)


def _make_quote(conversation_id: uuid.UUID) -> QuoteOut:
    """The open quote for the chat's chosen Service: the old one if it is still open, else a new one."""
    with Session(get_engine()) as session, session.begin():
        set_lock_timeout(session, 2)
        service_id = inbox_service.chosen_service_id(session, conversation_id)
        if service_id is None:  # cannot happen at step price (service_id is a needed detail)
            raise NotFound()
        return bookings_service.quote_price(session, conversation_id, service_id)
