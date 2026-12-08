# The Booking Request in a turn (Story 6.6, FR-16a, AR-13, AR-14): CODE makes it, never the AI.
#
# settle_request runs before AI call 1, after settle_quote. At step slot, a tapped Slot chip asks
# bookings for a Booking Request at that time. It is a code action (actions.run_action): its own
# short transaction, and bookings takes the capacity lock BEFORE inbox locks the chat (AD-15).
# The three endings:
#   - saved            -> the flow is at "sent"; the AI words the thanks.
#   - the time is gone -> read the free times again; the turn sends SLOT_TAKEN_TEXT (or
#                         NO_OTHER_SLOT_TEXT) with the new chips, and makes no AI call.
#   - over a limit     -> a person takes over (NoAIReply "hand_off"): one chat, browser or IP
#                         may not hold many times at once (anti-hoarding).
# No log line here holds a time, an id, or the IP hash (AD-13).
import logging
import uuid

from sqlalchemy.orm import Session

from app.modules.agent.actions import run_action
from app.modules.agent.context import read_slot_times
from app.modules.agent.flow import BookingFlow, SlotTime
from app.modules.agent.metered import NoAIReply
from app.modules.bookings import service as bookings_service
from app.modules.bookings.schemas import BookingState, RequestChoice
from app.modules.bookings.service import SlotUnavailable, TooManyOpenRequests
from app.modules.inbox import service as inbox_service
from app.modules.inbox.schemas import ChatAction, SlotChip

logger = logging.getLogger(__name__)

# Fixed copy: code knows exactly what happened, so no AI call words it.
SLOT_TAKEN_TEXT = "Sorry, that time was just taken. Here are other times:"
NO_OTHER_SLOT_TEXT = "Sorry, that time was just taken. There is no other free time in the next 7 days."


def settle_request(conversation_id: uuid.UUID, flow: BookingFlow, tapped: ChatAction | None) -> BookingFlow:
    """The flow after code acted on a tapped Slot chip: a Booking Request, or fresh times.
    tapped: the chip the Customer tapped this turn (context.tapped_chip), or None.
    The caller is inside the chat's tenant_scope, with no transaction open. Raises NoAIReply."""
    if flow.step != "slot" or not isinstance(tapped, SlotChip) or flow.quote is None:
        return flow
    choice = RequestChoice(quote_id=flow.quote.quote_id, starts_at=tapped.starts_at)

    def request(session: Session) -> BookingState:
        out = bookings_service.create_request(
            session, choice, lambda: inbox_service.lock_chat_for_request(session, conversation_id)
        )
        return out.state

    try:
        # The REAL state of the saved (or repeated) request: the turn never claims more than it did.
        state = run_action(request)
    except SlotUnavailable:
        return flow.with_slots(_fresh_times(conversation_id), slot_taken=True)
    except TooManyOpenRequests as error:
        logger.warning("booking request refused", extra={"limit": error.limit})
        raise NoAIReply("hand_off") from None
    return flow.with_booking(state)


def _fresh_times(conversation_id: uuid.UUID) -> tuple[SlotTime, ...]:
    """The free times now, after the tapped one was taken. A read only: no chat lock needed."""

    def read(session: Session) -> tuple[SlotTime, ...]:
        service_id = inbox_service.chosen_service_id(session, conversation_id)
        return () if service_id is None else read_slot_times(session, service_id, None)

    return run_action(read)
