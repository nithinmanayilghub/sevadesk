# Tap settlement (2026-12-08 refactor; Stories 6.5 and 6.6, AR-13, AR-14): every code action of a
# turn, in ONE place and ONE order. CODE acts on the chip the Customer tapped; the AI never does.
#
# settle_tap runs before AI call 1 (with the tapped chip), and again after a save (with no chip).
# The order is this module's job, so no caller has to know it:
#   1. "Talk to the team" -> a person takes over at once (NoAIReply "hand_off"). Nothing is written.
#   2. The Price quote: a tapped Accept accepts the chat's CURRENT open quote; at step price with
#      no open quote, code makes one. After an accept, the free times are read, so this reply
#      already shows the Slot chips.
#   3. The Booking Request on a tapped Slot chip (bookings takes the capacity lock BEFORE inbox
#      locks the chat, AD-15). Saved -> step sent. The time is gone -> fixed copy and fresh chips,
#      with no AI call. Over an anti-hoarding limit -> a person takes over.
#
# Each write is a code action: its own short transaction, and only while the Agent still has the
# chat (FR-21). The quote writes take no capacity lock, so actions.run_write runs the gate for
# them; the Booking Request's gate is inbox's callback, which bookings calls after its capacity
# lock. A failure ends the turn: hand_off when a person took the chat (why chat_taken) or a limit
# refused the request (why open_request_limit), tool_failed on a database error or NotFound.
# No log line here holds a Price, a time, an id, or the IP hash (AD-13).
import logging
import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.errors import NotFound
from app.modules.agent.actions import run_action, run_write
from app.modules.agent.context import free_times
from app.modules.agent.flow import BookingFlow, SlotTime
from app.modules.agent.metered import NoAIReply
from app.modules.bookings import service as bookings_service
from app.modules.bookings.schemas import BookingState, QuoteOut, RequestChoice
from app.modules.bookings.service import SlotUnavailable, TooManyOpenRequests
from app.modules.inbox import agent_chat
from app.modules.inbox.schemas import ActionChip, ChatAction, PriceChip, SlotChip

logger = logging.getLogger(__name__)

# Fixed copy: code knows exactly what happened, so no AI call words it.
SLOT_TAKEN_TEXT = "Sorry, that time was just taken. Here are other times:"
NO_OTHER_SLOT_TEXT = "Sorry, that time was just taken. There is no other free time in the next 7 days."


@dataclass(frozen=True)
class Settled:
    """What the code actions left. flow: the step, chips and prompt words that follow.
    fixed_text: set when code already knows the whole reply (the tapped time was taken): the turn
    sends it with flow.chips() and makes NO AI call. None: the AI words the reply."""

    flow: BookingFlow
    fixed_text: str | None = None


def settle_tap(conversation_id: uuid.UUID, flow: BookingFlow, tapped: ChatAction | None) -> Settled:
    """Run this turn's code actions in order. tapped: the chip the Customer tapped this turn
    (context.tapped_chip), or None (e.g. after a save). The caller is inside the chat's
    tenant_scope, with no transaction open. Raises NoAIReply."""
    if isinstance(tapped, ActionChip) and tapped.action == "talk_to_team":
        raise NoAIReply("hand_off", why="asked_for_person")  # 1. a person, before any write
    flow = _settle_quote(conversation_id, flow, tapped)  # 2.
    if flow.step == "slot" and isinstance(tapped, SlotChip):
        return _request(conversation_id, flow, tapped)  # 3.
    return Settled(flow)


# ---------------------------------------------------------------- 2. the Price quote (Story 6.5)
def _settle_quote(conversation_id: uuid.UUID, flow: BookingFlow, tapped: ChatAction | None) -> BookingFlow:
    """A tapped accept counts only for the chat's CURRENT open quote: a tap on an expired quote, or
    on a quote for another Service, accepts nothing. Then, at price with no open quote, make one."""
    quote = flow.quote
    if (
        flow.step == "price"
        and quote is not None
        and isinstance(tapped, PriceChip)
        and tapped.quote_id == quote.quote_id
    ):
        flow = flow.with_quote(_accept(conversation_id, quote))
        if flow.step == "slot":  # accepted: this reply shows the free times
            flow = flow.with_slots(_free_times(conversation_id))
    if flow.step == "price" and flow.quote is None:
        flow = flow.with_quote(_make_quote(conversation_id))
    return flow


def _accept(conversation_id: uuid.UUID, quote: QuoteOut) -> QuoteOut | None:
    """Accept this quote. Returns the quote as it is now: accepted, or None when it expired in
    between (the guarded UPDATE in bookings refuses it, and then there is no open quote)."""

    def accept(session: Session) -> QuoteOut | None:
        bookings_service.accept_quote(session, conversation_id, quote.quote_id)
        since = agent_chat.booking_details(session, conversation_id).round_started_at
        return bookings_service.current_quote(session, conversation_id, quote.service_id, since)

    return run_write(conversation_id, accept)


def _make_quote(conversation_id: uuid.UUID) -> QuoteOut:
    """The open quote for the chat's chosen Service: the old one if it is still open, else a new one."""

    def make(session: Session) -> QuoteOut:
        details = agent_chat.booking_details(session, conversation_id)
        if details.service_id is None:  # cannot happen at step price (service_id is a needed detail)
            raise NotFound()
        # Only this booking round's quotes count (issue #125): a new job gets its own Price.
        return bookings_service.quote_price(session, conversation_id, details.service_id, details.round_started_at)

    return run_write(conversation_id, make)


# ---------------------------------------------------------------- 3. the Booking Request (Story 6.6)
def _request(conversation_id: uuid.UUID, flow: BookingFlow, tapped: SlotChip) -> Settled:
    """Ask bookings for a Booking Request at the tapped time. Step slot always has a quote."""
    assert flow.quote is not None
    choice = RequestChoice(quote_id=flow.quote.quote_id, starts_at=tapped.starts_at)

    def request(session: Session) -> BookingState:
        out = bookings_service.create_request(
            session, choice, lambda: agent_chat.lock_chat_for_request(session, conversation_id)
        )
        return out.state

    try:
        # The REAL state of the saved (or repeated) request: the turn never claims more than it did.
        state = run_action(request)
    except SlotUnavailable:
        times = _free_times(conversation_id)
        return Settled(flow.with_slots(times), SLOT_TAKEN_TEXT if times else NO_OTHER_SLOT_TEXT)
    except TooManyOpenRequests as error:
        logger.warning("booking request refused", extra={"limit": error.limit})
        raise NoAIReply("hand_off", why="open_request_limit") from None
    return Settled(flow.with_booking(state))


def _free_times(conversation_id: uuid.UUID) -> tuple[SlotTime, ...]:
    """The free times now, for the chat's chosen Service. A read only: no chat lock needed."""
    return run_action(lambda session: free_times(session, conversation_id))
