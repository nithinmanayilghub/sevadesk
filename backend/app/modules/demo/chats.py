# The demo activity (Story 8.2): chats, a Booking Request and Bookings for one seeded Business.
#
# Every step uses the SAME public functions the real paths use: a Customer send (receive_message),
# the Agent's reply and request steps (agent_chat, bookings), and the team's buttons (take over,
# book). So the demo data passes every rule real data passes (AD-2). It never commits (AD-15)
# and never asks the AI: the reply job that receive_message returns is dropped.
import uuid
from collections.abc import Iterator
from datetime import datetime

from sqlalchemy.orm import Session

from app.core.tenancy import tenant_scope
from app.core.tokens import new_token
from app.modules.accounts import service as accounts_service
from app.modules.bookings import service as bookings_service
from app.modules.bookings.schemas import RequestChoice
from app.modules.demo.data import DEMO_CHATS, DEMO_PHONE_INS, SeedChat
from app.modules.demo.seed import SeededBusiness
from app.modules.inbox import agent_chat
from app.modules.inbox import service as inbox_service
from app.modules.inbox.schemas import BookingDetailsIn, ChatSendIn, ConversationBookingIn, PhoneBookingIn
from app.modules.inbox.webchat import WebchatChannel

# The seed is not a real browser. The IP only feeds a one-way hash for the anti-hoarding count.
SEED_IP = "127.0.0.1"


def seed_activity(session: Session, seeded: SeededBusiness) -> None:
    """Add the demo chats and Bookings (data.py) to one seeded Business."""
    with tenant_scope(seeded.business_id):
        # A team Business has several Technicians: each confirmed Booking names a different one,
        # because one Technician cannot do two jobs at the same time (and with 2+ Technicians
        # bookings refuses "no Technician picked"). A solo Business passes None.
        technicians = accounts_service.active_technician_ids(session)
        picks = iter(technicians if len(technicians) > 1 else [])

        for chat in DEMO_CHATS[seeded.key]:
            _seed_chat(session, seeded, chat, picks)

        for phone_in in DEMO_PHONE_INS[seeded.key]:
            service_id = seeded.service_ids[phone_in.service]
            inbox_service.create_phone_booking(
                session,
                seeded.owner,
                PhoneBookingIn(
                    service_id=service_id,
                    starts_at=_first_free_slot(session, service_id),
                    technician_membership_id=next(picks, None),
                    customer_name=phone_in.name,
                    customer_phone=phone_in.phone,
                ),
            )


def _seed_chat(session: Session, seeded: SeededBusiness, chat: SeedChat, picks: Iterator[uuid.UUID]) -> None:
    # 1. The Customer writes, from a new browser (a fresh visitor token).
    channel = WebchatChannel(new_token())
    sent, _job = inbox_service.receive_message(
        session, channel, ChatSendIn(body=chat.customer_says, client_message_id=uuid.uuid4()), SEED_IP
    )
    conversation_id = channel.find_conversation(session).id

    # 2. The Agent answers (the text is fixed: no AI call).
    if agent_chat.save_agent_reply(session, conversation_id, sent.seq, chat.agent_says) is None:
        raise RuntimeError("The demo Agent reply was not saved")

    # 3. How the chat ends.
    service_id = seeded.service_ids[chat.service]
    if chat.outcome == "handoff":
        inbox_service.take_over(session, seeded.owner, conversation_id)
    elif chat.outcome == "booked":
        inbox_service.create_conversation_booking(
            session,
            seeded.owner,
            conversation_id,
            ConversationBookingIn(
                service_id=service_id,
                starts_at=_first_free_slot(session, service_id),
                technician_membership_id=next(picks, None),
            ),
        )
    elif chat.outcome == "requested":
        _request(session, conversation_id, service_id, chat)


def _request(session: Session, conversation_id: uuid.UUID, service_id: uuid.UUID, chat: SeedChat) -> None:
    # The Agent's own steps (Story 6.6): save the details, quote the Price, the Customer
    # accepts it, then a Booking Request for the first free time.
    details = BookingDetailsIn(
        name=chat.customer_name, phone=chat.customer_phone, address=chat.address, service_id=str(service_id)
    )
    agent_chat.save_booking_details(session, conversation_id, details)
    quote = bookings_service.quote_price(session, conversation_id, service_id)
    if not bookings_service.accept_quote(session, conversation_id, quote.quote_id):
        raise RuntimeError("The demo quote was not accepted")
    starts_at = bookings_service.free_slots_for_chat(session, service_id)[0].start
    bookings_service.create_request(
        session,
        RequestChoice(quote_id=quote.quote_id, starts_at=starts_at),
        lambda: agent_chat.lock_chat_for_request(session, conversation_id),
    )


def _first_free_slot(session: Session, service_id: uuid.UUID) -> datetime:
    # Read again before each Booking: the one before took a Slot.
    return bookings_service.free_slots_for_chat(session, service_id)[0].start
