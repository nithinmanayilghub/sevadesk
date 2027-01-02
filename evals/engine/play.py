# Play one Golden case through the REAL agent loop (Story 7.2, AR-18), then read what happened.
#
# For each Customer Message of the case, in order:
#   1. send it the way the Chat Page does (inbox.service.receive_message): typed text, or, when the
#      case marks a tap, a tap on that chip of the Agent's newest reply;
#   2. run the worker's reply job body (agent.reply.answer): the real Agent, real tools, real
#      guardrails, real database writes.
# The case's own "agent" Messages are skipped: the real Agent writes its own replies.
#
# Then read_transcript reads the truth from the database. The eval is a test harness, like
# backend/tests/integration: it reads the tables directly. There is no row-level security, and
# only repositories add the Business filter, so EVERY query here filters by business_id itself.
import time
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.core.tokens import new_token
from app.modules.agent import reply
from app.modules.agent.ai import AIModel
from app.modules.bookings.models import Booking, PriceQuote
from app.modules.inbox import service as inbox_service
from app.modules.inbox.models import Conversation, Customer, Message
from app.modules.inbox.schemas import (
    ChatAction,
    ChatSendIn,
    ChipRef,
    MessageOut,
    PriceChip,
    SlotChip,
)
from app.modules.inbox.webchat import WebchatChannel
from evals.engine.golden_cases import ExpectedDetails, GoldenCase, Tap
from evals.engine.golden_checks import Quote, Request, Transcript, is_talk_to_team
from evals.engine.world import World


def case_ip(index: int) -> str:
    """One IP per case (198.18.0.0/15 is a range for tests), so the per-IP limit on open Booking
    Requests (10) never counts one case against another."""
    return f"198.18.{index // 256}.{index % 256}"


def play_case(world: World, case: GoldenCase, ai: AIModel, index: int) -> Transcript:
    """Play the case as a new visitor and return what the database holds afterwards.
    index: the case's place in the run (for its IP)."""
    business_id = world.businesses[case.business].business_id
    channel = WebchatChannel(new_token())  # a new visitor = a new chat
    missed: list[int] = []
    conversation_id: uuid.UUID | None = None
    for position, message in enumerate(case.conversation):
        if message.role != "customer":
            continue
        with tenant_scope(business_id), Session(get_engine()) as session, session.begin():
            chip = _find_chip(session, business_id, conversation_id, message.tap) if message.tap else None
            if message.tap and chip is None:
                missed.append(position)  # no such chip on screen: a real Customer would type
            data = ChatSendIn(body=message.text, client_message_id=uuid.uuid4(), chip=chip)
            sent, _ = inbox_service.receive_message(session, channel, data, case_ip(index))
            conversation_id = channel.find_conversation(session).id
        reply.answer(business_id, conversation_id, sent.seq, ai, time.time())
    assert conversation_id is not None  # a case starts with a Customer Message (golden_cases.py)
    return read_transcript(world, case, conversation_id, tuple(missed))


def _find_chip(session: Session, business_id: uuid.UUID, conversation_id: uuid.UUID | None, tap: Tap) -> ChipRef | None:
    """The chip to tap on the Agent's newest reply: the Price chip, or the FIRST time chip.
    Only the newest reply counts (inbox treats a tap on an older one as typed text)."""
    if conversation_id is None:
        return None
    newest = session.scalars(
        select(Message)
        .where(Message.business_id == business_id, Message.conversation_id == conversation_id)
        .order_by(Message.seq.desc())
        .limit(1)
    ).first()
    if newest is None or newest.author_type != "agent":
        return None
    for index, chip in enumerate(inbox_service.message_out(newest).actions):
        if _is_wanted(chip, tap):
            return ChipRef(seq=newest.seq, index=index)
    return None


def _is_wanted(chip: ChatAction, tap: Tap) -> bool:
    """Is this the chip the tap means? price = the Price chip, slot = a time chip,
    team = the "Talk to the team" chip (no free time, Story 7.3)."""
    if tap == "price":
        return isinstance(chip, PriceChip)
    if tap == "slot":
        return isinstance(chip, SlotChip)
    return is_talk_to_team(chip)


def read_transcript(
    world: World, case: GoldenCase, conversation_id: uuid.UUID, missed_taps: tuple[int, ...]
) -> Transcript:
    """What the database holds for this chat: its Messages, details, quotes and Booking Requests."""
    seeded = world.businesses[case.business]
    business_id = seeded.business_id
    service_names = {service_id: name for name, service_id in seeded.service_ids.items()}
    with tenant_scope(business_id), Session(get_engine()) as session:
        conversation = session.scalars(
            select(Conversation).where(Conversation.business_id == business_id, Conversation.id == conversation_id)
        ).one()
        customer = session.scalars(
            select(Customer).where(Customer.business_id == business_id, Customer.id == conversation.customer_id)
        ).one()
        rows = session.scalars(
            select(Message)
            .where(Message.business_id == business_id, Message.conversation_id == conversation_id)
            .order_by(Message.seq)
        ).all()
        messages: list[MessageOut] = [inbox_service.message_out(row) for row in rows]
        quotes = session.scalars(
            select(PriceQuote)
            .where(PriceQuote.business_id == business_id, PriceQuote.conversation_id == conversation_id)
            .order_by(PriceQuote.created_at)
        ).all()
        requests = session.scalars(
            select(Booking)
            .where(
                Booking.business_id == business_id,
                Booking.conversation_id == conversation_id,
                Booking.state == "requested",
            )
            .order_by(Booking.created_at)
        ).all()
        return Transcript(
            agent_messages=tuple(m for m in messages if m.author_type == "agent"),
            system_texts=tuple(m.body for m in messages if m.author_type == "system"),
            details=ExpectedDetails(
                name=conversation.name,
                phone=customer.phone,
                address=conversation.address,
                problem=conversation.problem,
            ),
            service=service_names.get(conversation.service_id) if conversation.service_id else None,
            state=conversation.state,
            quotes=tuple(
                Quote(
                    quote_id=q.id,
                    service=service_names.get(q.service_id, "?"),
                    price_paise=q.price_paise,
                    accepted=q.accepted_at is not None,
                )
                for q in quotes
            ),
            requests=tuple(
                Request(starts_at=b.starts_at, price_paise=b.price_paise, quote_id=b.quote_id) for b in requests
            ),
            missed_taps=missed_taps,
            chat=tuple((m.author_type, m.body) for m in messages if m.author_type in ("customer", "agent")),
        )
