# The Price quote in a turn (Story 6.5, AR-13): CODE makes it and accepts it, never the AI.
#
# settle_quote runs before AI call 1, and again after a save that completed the details:
#   1. A tap on Accept counts only for the chat's CURRENT open quote (the one the flow holds).
#      A tap on an expired quote, or on a quote for another Service, accepts nothing.
#   2. At step price with no open quote (none yet, or the old one expired): make one.
# Each write is a code action (actions.run_action): its own short transaction, and only while the
# Agent still has the chat (inbox.lock_chat_for_agent, FR-21). A failure ends the turn there:
# hand_off when a person took the chat, tool_failed on a database error or NotFound.
# No log line and no trace note here holds a Price or a quote id (AD-13).
import uuid

from sqlalchemy.orm import Session

from app.core.errors import NotFound
from app.modules.agent.actions import run_action
from app.modules.agent.flow import BookingFlow
from app.modules.bookings import service as bookings_service
from app.modules.bookings.schemas import QuoteOut
from app.modules.inbox import service as inbox_service
from app.modules.inbox.schemas import ChatAction, PriceChip


def settle_quote(conversation_id: uuid.UUID, flow: BookingFlow, tapped: ChatAction | None) -> BookingFlow:
    """The flow after code acted on the quote: a tapped accept, then a new quote if one is needed.
    tapped: the chip the Customer tapped this turn (context.tapped_chip), or None.
    The caller is inside the chat's tenant_scope, with no transaction open. Raises NoAIReply."""
    quote = flow.quote
    accepted = isinstance(tapped, PriceChip) and quote is not None and tapped.quote_id == quote.quote_id
    if flow.step == "price" and accepted:
        flow = flow.with_quote(_accept(conversation_id, quote))
    if flow.step == "price" and flow.quote is None:
        flow = flow.with_quote(_make_quote(conversation_id))
    return flow


def _accept(conversation_id: uuid.UUID, quote: QuoteOut) -> QuoteOut | None:
    """Accept this quote. Returns the quote as it is now: accepted, or None when it expired in
    between (the guarded UPDATE in bookings refuses it, and then there is no open quote)."""

    def accept(session: Session) -> QuoteOut | None:
        inbox_service.lock_chat_for_agent(session, conversation_id)
        bookings_service.accept_quote(session, conversation_id, quote.quote_id)
        return bookings_service.current_quote(session, conversation_id, quote.service_id)

    return run_action(accept)


def _make_quote(conversation_id: uuid.UUID) -> QuoteOut:
    """The open quote for the chat's chosen Service: the old one if it is still open, else a new one."""

    def make(session: Session) -> QuoteOut:
        inbox_service.lock_chat_for_agent(session, conversation_id)
        service_id = inbox_service.chosen_service_id(session, conversation_id)
        if service_id is None:  # cannot happen at step price (service_id is a needed detail)
            raise NotFound()
        return bookings_service.quote_price(session, conversation_id, service_id)

    return run_action(make)
