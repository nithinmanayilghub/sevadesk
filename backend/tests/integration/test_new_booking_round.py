# Integration tests: a second booking in the same chat (issue #125).
#
# A "booking round" is one job in a chat: details -> Price -> time -> Booking Request. After the
# newest Booking is closed (confirmed, declined, expired, ...), the Agent may start a NEW round:
# agent_chat.start_new_booking clears the job details (problem, Service), keeps the person's
# details (name, phone, address), and sets conversations.booking_round_started_at. Bookings and
# quotes made before that marker no longer count for the chat.
import logging
from datetime import timedelta

import pytest
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import fixed_clock, owner_actor  # noqa: F401
from tests.integration.test_agent_price import newest, quotes
from tests.integration.test_agent_reply import RecordingAI, save_all_details, turn_lines
from tests.integration.test_agent_slots import at_slot, bookings_of, tap
from tests.integration.test_inbox_reply import take_over

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.agent.ai import ToolCall
from app.modules.agent.context import read_flow
from app.modules.agent.flow import BookingFlow
from app.modules.bookings import service as bookings_service
from app.modules.bookings.models import Booking
from app.modules.inbox import agent_chat, poll
from app.modules.inbox.agent_chat import ChatTaken
from app.modules.inbox.models import Conversation, Customer
from app.modules.inbox.repository import ConversationRepository

pytestmark = pytest.mark.usefixtures("fixed_clock")


def new_round(chat) -> list[str]:
    """start_new_booking in its own transaction, as the Agent's tool runs it. Returns missing."""
    with tenant_scope(chat.business_id), Session(get_engine()) as session, session.begin():
        return agent_chat.start_new_booking(session, chat.conversation_id).missing


def conversation_row(chat) -> Conversation:
    with Session(get_engine()) as session:
        return session.get_one(Conversation, chat.conversation_id)


def details(chat) -> agent_chat.ChatDetails:
    with tenant_scope(chat.business_id), Session(get_engine()) as session:
        return agent_chat.booking_details(session, chat.conversation_id)


# ---------------------------------------------------------------- Task 1: the round marker
def test_start_new_booking_clears_job_keeps_person(chat):
    # Behaviour: a new round forgets the JOB (problem, Service) but keeps the PERSON
    # (name, phone, address): it is the same Customer asking for another visit.
    chat.send("Hi")
    save_all_details(chat)
    assert new_round(chat) == ["problem", "service_id"]
    row = conversation_row(chat)
    assert (row.problem, row.service_id) == (None, None)
    assert (row.name, row.address) == ("Asha", "Flat 4")
    assert row.booking_round_started_at is not None
    with Session(get_engine()) as session:
        assert session.get_one(Customer, row.customer_id).phone is not None


def test_booking_details_reads_round_start(chat):
    chat.send("Hi")
    save_all_details(chat)
    assert details(chat).round_started_at is None
    new_round(chat)
    assert details(chat).round_started_at == conversation_row(chat).booking_round_started_at


def test_start_new_booking_refuses_a_taken_chat(chat):
    # Behaviour (FR-21): a person has the chat -> the Agent writes nothing.
    chat.send("Hi")
    save_all_details(chat)
    take_over(chat.business_id, chat.conversation_id)
    with pytest.raises(ChatTaken):
        new_round(chat)
    row = conversation_row(chat)
    assert row.problem == "Fan noise" and row.booking_round_started_at is None


def test_start_new_booking_twice_is_harmless(chat):
    # Behaviour: a retried tool call gives the same answer and no error.
    chat.send("Hi")
    save_all_details(chat)
    assert new_round(chat) == new_round(chat) == ["problem", "service_id"]


# ---------------------------------------------------------------- Task 2: the old round no longer counts
def booked(chat, close: str = "confirm") -> Booking:
    """Round 1 done: details, Price accepted, a time tapped (a Request), then the team closes it
    (confirm or decline). Returns the Booking as it is now."""
    at_slot(chat)
    tap(chat, 0)
    [booking] = bookings_of(chat)
    with tenant_scope(chat.business_id), Session(get_engine()) as session, session.begin():
        actor = owner_actor(chat.business_id)
        if close == "confirm":
            bookings_service.confirm_request(session, actor, booking.id, None)
        else:
            bookings_service.decline_request(session, actor, booking.id)
    [booking] = bookings_of(chat)
    return booking


def flow_of(chat) -> BookingFlow:
    with tenant_scope(chat.business_id), Session(get_engine()) as session, session.begin():
        return read_flow(session, chat.conversation_id)


def test_old_round_booking_is_ignored(chat):
    # Behaviour: a confirmed Booking keeps the chat at "sent"; after a new round it no longer
    # counts, so the chat is back at "collect" (the job details are gone).
    booked(chat)
    assert flow_of(chat).step == "sent"
    new_round(chat)
    flow = flow_of(chat)
    assert (flow.booking_state, flow.step) == (None, "collect")


def test_booking_after_round_start_counts(chat):
    booking = booked(chat)
    with tenant_scope(chat.business_id), Session(get_engine()) as session:
        before = booking.created_at - timedelta(seconds=1)
        assert bookings_service.chat_booking(session, chat.conversation_id, since=before).state == "confirmed"
        assert bookings_service.chat_booking(session, chat.conversation_id).state == "confirmed"
        assert bookings_service.chat_booking(session, chat.conversation_id, since=booking.created_at) is None


def test_poll_snapshot_hides_booking_from_old_round(chat):
    # Behaviour: after a new round, a Chat Page reload shows no old Booking card.
    booked(chat)
    new_round(chat)
    with tenant_scope(chat.business_id), Session(get_engine()) as session, session.begin():
        conversation = ConversationRepository(session).get(chat.conversation_id)
        assert poll.poll_conversation(session, conversation, 0).snapshot.booking is None


def test_old_round_accepted_quote_is_ignored(chat):
    # Regression (plan review gap 3): an accepted quote that never made a Booking lives 24 h.
    # In a new round it must not count, or the Customer would skip the Price for the new job.
    at_slot(chat)  # the quote is accepted, and no time is tapped
    [old] = quotes(chat)
    new_round(chat)
    since = conversation_row(chat).booking_round_started_at
    with tenant_scope(chat.business_id), Session(get_engine()) as session, session.begin():
        assert bookings_service.current_quote(session, chat.conversation_id, old.service_id) is not None
        assert bookings_service.current_quote(session, chat.conversation_id, old.service_id, since=since) is None
        fresh = bookings_service.quote_price(session, chat.conversation_id, old.service_id, since=since)
    assert fresh.quote_id != old.id and not fresh.accepted


# ---------------------------------------------------------------- Task 4: the tool in a turn
NEW_BOOKING = ToolCall("c1", "start_new_booking", {})


def test_turn_starts_a_second_booking(chat, caplog):
    # Behaviour (the bug in #125): after a confirmed Booking, a new job no longer hands off.
    # The AI calls start_new_booking; the reply asks for the Service again, with its chips.
    booked(chat)
    chat.send("I also need my AC fixed")
    ai = RecordingAI(script=[NEW_BOOKING])
    with caplog.at_level(logging.INFO):
        chat.answer(newest(chat).seq, ai)
    line = turn_lines(caplog)[-1]
    assert (line.step_before, line.step_after, line.tool, line.outcome) == (
        "sent",
        "collect",
        "start_new_booking",
        "replied",
    )
    assert "start_new_booking" in ai.offered[0]
    reply = newest(chat)
    assert reply.author_type == "agent" and [chip["type"] for chip in reply.actions] == ["service"]
    assert conversation_row(chat).state == "agent"


def test_declined_chat_at_price_offers_new_booking(chat, caplog):
    # Behaviour: a declined Request puts the chat back at price (a new quote for the same job);
    # the AI may still start a booking for a different job there.
    booked(chat, close="decline")
    chat.send("Something else")
    ai = RecordingAI()
    with caplog.at_level(logging.INFO):
        chat.answer(newest(chat).seq, ai)
    assert turn_lines(caplog)[-1].step_before == "price"
    assert "start_new_booking" in ai.offered[0]


def test_new_round_same_service_gets_a_fresh_quote(chat, caplog):
    # Behaviour: the second job may be the SAME Service. It gets a new quote and shows the Price
    # again: the first job's quote is never reused.
    booking = booked(chat)
    new_round(chat)
    chat.send("Same thing again please")
    save = ToolCall("c1", "save_booking_details", {"problem": "Fan noise again", "service_id": str(booking.service_id)})
    with caplog.at_level(logging.INFO):
        chat.answer(newest(chat).seq, RecordingAI(script=[save]))
    assert turn_lines(caplog)[-1].step_after == "price"
    newest_quote = quotes(chat)[-1]
    assert newest_quote.id != booking.quote_id and newest_quote.accepted_at is None
    assert newest(chat).actions[0]["type"] == "price"


class TakeOverAI(RecordingAI):
    """Asks for start_new_booking, but a person takes the chat while the AI is thinking."""

    def __init__(self, chat):
        super().__init__(script=[NEW_BOOKING])
        self.chat = chat

    def reply(self, *args, **kwargs):
        if not self.offered:  # the first call: a person takes over before the tool runs
            take_over(self.chat.business_id, self.chat.conversation_id)
        return super().reply(*args, **kwargs)


def test_turn_taken_before_the_tool_clears_nothing(chat, caplog):
    # Behaviour (FR-21): a person took the chat mid-turn -> the tool writes nothing, the turn ends
    # as a hand-off with no Agent reply, and round 1's details and Booking still count.
    booked(chat)
    chat.send("I also need my AC fixed")
    agent_replies = len(chat.agent_bodies())
    with caplog.at_level(logging.INFO):
        chat.answer(newest(chat).seq, TakeOverAI(chat))
    assert turn_lines(caplog)[-1].outcome == "hand_off"
    assert len(chat.agent_bodies()) == agent_replies
    row = conversation_row(chat)
    assert row.problem == "Fan noise" and row.booking_round_started_at is None
