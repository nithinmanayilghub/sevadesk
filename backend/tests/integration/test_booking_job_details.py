# A Booking keeps its OWN copy of the job's address and problem (Story 9.1, FR-32).
#
# The chat (conversations) can change later: a second booking in the same chat clears its problem
# (issue #125). The Technician still needs the first job's details, so the Booking copies them at
# the moment it is saved.
#
# The shop and the fixed clock: see booking_helpers.py ("now" = Mon 30 Nov 2026 00:00 IST).
import uuid

import pytest
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import MON_10, fixed_clock, make_shop  # noqa: F401
from tests.integration.test_booking_requests import ADDRESS, bookings_of, ready_chat, request, sql
from tests.integration.test_inbox_list import new_chat

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.bookings.models import Booking
from app.modules.inbox import agent_chat
from app.modules.inbox.models import Conversation

pytestmark = pytest.mark.usefixtures("fixed_clock")

PROBLEM = "Fan noise"


def set_job_details(chat: uuid.UUID) -> None:
    sql("UPDATE conversations SET address = :a, problem = :p WHERE id = :c", a=ADDRESS, p=PROBLEM, c=chat)


def test_request_copies_address_and_problem(sign_up_owner):
    # Behaviour: a Slot tap in the chat saves the chat's address and problem on the Booking.
    _, business_id, service_id = make_shop(sign_up_owner)
    chat, quote_id = ready_chat(business_id, service_id)
    set_job_details(chat)

    request(business_id, chat, quote_id)

    [row] = bookings_of(chat)
    assert (row.address, row.problem) == (ADDRESS, PROBLEM)


def test_team_booking_from_chat_copies_address_and_problem(sign_up_owner):
    # Behaviour: a Booking that Staff make by hand from a chat gets the same copy.
    owner, business_id, service_id = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    set_job_details(chat)

    response = owner.post(
        f"/api/v1/inbox/conversations/{chat}/bookings",
        json={"service_id": str(service_id), "starts_at": MON_10.isoformat()},
    )

    assert response.status_code == 201, response.text
    [row] = bookings_of(chat)
    assert (row.address, row.problem) == (ADDRESS, PROBLEM)


def test_second_booking_round_keeps_first_jobs_problem(sign_up_owner):
    # Regression: a second booking in the same chat clears the CHAT's problem. The first job's
    # own copy must stay.
    _, business_id, service_id = make_shop(sign_up_owner)
    chat, quote_id = ready_chat(business_id, service_id)
    set_job_details(chat)
    request(business_id, chat, quote_id)

    with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
        agent_chat.start_new_booking(session, chat)

    with Session(get_engine()) as session:
        assert session.get_one(Conversation, chat).problem is None  # the chat forgot it
    [row] = bookings_of(chat)
    assert row.problem == PROBLEM  # the job did not


def test_phone_booking_has_no_address_or_problem(sign_up_owner):
    # Behaviour: a phone-in Booking has no chat, so nothing to copy. The page says "Not given".
    owner, _, service_id = make_shop(sign_up_owner)

    response = owner.post(
        "/api/v1/inbox/phone-bookings",
        json={
            "customer_name": "Asha",
            "customer_phone": "9876543210",
            "service_id": str(service_id),
            "starts_at": MON_10.isoformat(),
        },
    )

    assert response.status_code == 201, response.text
    with Session(get_engine()) as session:
        row = session.get_one(Booking, uuid.UUID(response.json()["booking_id"]))
        assert (row.address, row.problem) == (None, None)
