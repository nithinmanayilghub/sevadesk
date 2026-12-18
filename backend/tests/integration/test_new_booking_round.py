# Integration tests: a second booking in the same chat (issue #125).
#
# A "booking round" is one job in a chat: details -> Price -> time -> Booking Request. After the
# newest Booking is closed (confirmed, declined, expired, ...), the Agent may start a NEW round:
# agent_chat.start_new_booking clears the job details (problem, Service), keeps the person's
# details (name, phone, address), and sets conversations.booking_round_started_at. Bookings and
# quotes made before that marker no longer count for the chat.
import pytest
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import fixed_clock  # noqa: F401
from tests.integration.test_agent_reply import save_all_details
from tests.integration.test_inbox_reply import take_over

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.inbox import agent_chat
from app.modules.inbox.agent_chat import ChatTaken
from app.modules.inbox.models import Conversation, Customer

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
