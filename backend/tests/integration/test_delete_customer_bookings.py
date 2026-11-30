# Deleting a Customer also deletes their Bookings (refactor: the bookings delete door; Story 5.5,
# NFR-8, AR-11, AR-23).
#
# The door is bookings.delete_for_customer: Role check, capacity lock, delete the Bookings, THEN
# inbox's callback deletes inbox's own rows. All in the request's one transaction.
# The bug it fixes: before, a Customer with a Booking could not be deleted (the bookings foreign
# key refused, a 500). And the delete must take the capacity lock FIRST, like every flow that
# touches Bookings (AD-15), so it can never deadlock with a booking from the same chat.
# Story 5.5 adds: the Customer sheet counts their Bookings, and one test checks all five tables.
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import MON_10, fixed_clock, make_shop
from tests.integration.conftest import set_owner_roles
from tests.integration.test_inbox_delete_customer import NONE_LEFT, customer_of, details, ids_of, rows_left
from tests.integration.test_inbox_list import new_chat
from tests.integration.test_phone_booking import PHONE_URL, chat_url, phone_body
from tests.integration.test_phone_booking_lock_order import _first, _statements_of

from app.core.db import get_engine
from app.modules.bookings.models import Booking
from app.modules.inbox.models import Customer

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name


def _delete_url(customer_id: uuid.UUID) -> str:
    return f"/api/v1/inbox/customers/{customer_id}"


def _count(model, where) -> int:
    with Session(get_engine()) as session:
        return session.scalar(select(func.count()).select_from(model).where(where))


def _chat_with_booking(owner, business_id: uuid.UUID, service_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """A chat Customer with one Booking made from their chat.

    Returns (customer_id, conversation_id, booking_id).
    """
    conversation_id = new_chat(business_id)
    body = {"service_id": str(service_id), "starts_at": MON_10.isoformat()}
    response = owner.post(chat_url(conversation_id), json=body)
    assert response.status_code == 201, response.text
    return customer_of(conversation_id), conversation_id, uuid.UUID(response.json()["booking_id"])


def _phone_in_at_11(owner, service_id: uuid.UUID) -> uuid.UUID:
    """Another Customer books by phone at 11:00 (no chat). Returns the booking_id."""
    response = owner.post(PHONE_URL, json=phone_body(service_id, start=MON_10.replace(hour=11)))
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["booking_id"])


def test_delete_leaves_no_row_in_any_table(sign_up_owner):
    # Behaviour: after the delete, none of the five Customer tables holds a row of theirs.
    owner, business_id, service_id = make_shop(sign_up_owner)
    customer_id, conversation_id, _ = _chat_with_booking(owner, business_id, service_id)
    _, visitor_token_id = ids_of(conversation_id)  # read before the delete: the row goes

    response = owner.delete(_delete_url(customer_id))

    assert response.status_code == 204, response.text
    assert rows_left(customer_id, conversation_id, visitor_token_id) == NONE_LEFT
    assert _count(Booking, Booking.customer_id == customer_id) == 0


def test_delete_a_phone_in_customer(sign_up_owner):
    # Behaviour: a phone-in Customer (a name and phone, no chat) can be deleted; their rows go.
    owner, _, service_id = make_shop(sign_up_owner)
    booking_id = _phone_in_at_11(owner, service_id)
    with Session(get_engine()) as session:
        customer_id = session.get(Booking, booking_id).customer_id

    assert owner.delete(_delete_url(customer_id)).status_code == 204
    assert _count(Booking, Booking.id == booking_id) == 0
    assert _count(Customer, Customer.id == customer_id) == 0


def test_details_count_the_customers_bookings(sign_up_owner):
    # Behaviour: the sheet counts this Customer's Bookings, not another Customer's.
    owner, business_id, service_id = make_shop(sign_up_owner)
    _, conversation_id, _ = _chat_with_booking(owner, business_id, service_id)
    _phone_in_at_11(owner, service_id)  # someone else: not counted

    assert details(business_id, conversation_id).booking_count == 1


def test_details_count_cancelled_bookings_too(sign_up_owner):
    # Behaviour: a cancelled Booking still counts: the delete removes it too.
    owner, business_id, service_id = make_shop(sign_up_owner)
    _, conversation_id, booking_id = _chat_with_booking(owner, business_id, service_id)
    response = owner.post(f"/api/v1/bookings/{booking_id}/cancel")
    assert response.status_code == 200, response.text

    assert details(business_id, conversation_id).booking_count == 1


def test_delete_frees_the_customers_slot(sign_up_owner):
    # Behaviour: after the delete, the Slot their Booking held can be booked again.
    owner, business_id, service_id = make_shop(sign_up_owner)
    customer_id, _, _ = _chat_with_booking(owner, business_id, service_id)
    assert owner.delete(_delete_url(customer_id)).status_code == 204

    assert owner.post(PHONE_URL, json=phone_body(service_id)).status_code == 201


def test_delete_keeps_other_customers_bookings(sign_up_owner):
    # Behaviour: only this Customer's Bookings go; a phone-in Customer's Booking stays.
    owner, business_id, service_id = make_shop(sign_up_owner)
    customer_id, _, _ = _chat_with_booking(owner, business_id, service_id)
    other_booking_id = _phone_in_at_11(owner, service_id)

    assert owner.delete(_delete_url(customer_id)).status_code == 204
    assert _count(Booking, Booking.id == other_booking_id) == 1


def test_delete_takes_the_capacity_lock_before_touching_customers(sign_up_owner):
    # Behaviour: the delete takes the capacity lock first, like every Booking flow (AD-15, AR-23).
    owner, business_id, service_id = make_shop(sign_up_owner)
    customer_id, _, _ = _chat_with_booking(owner, business_id, service_id)

    statements = _statements_of(lambda: owner.delete(_delete_url(customer_id)), status=204)

    assert _first(statements, "pg_advisory_xact_lock") < _first(statements, "customers"), (
        "the delete touched customers before it took the capacity lock"
    )
    # Bookings point at the Customer, so they must go first (else the foreign key refuses).
    assert _first(statements, "DELETE FROM bookings") < _first(statements, "DELETE FROM customers")


def test_technician_only_cannot_delete_and_bookings_stay(sign_up_owner):
    # Behaviour: a Technician-only User gets 403, and nothing is deleted.
    owner, business_id, service_id = make_shop(sign_up_owner)
    customer_id, _, _ = _chat_with_booking(owner, business_id, service_id)
    set_owner_roles(business_id, ["technician"])

    assert owner.delete(_delete_url(customer_id)).status_code == 403
    assert _count(Booking, Booking.customer_id == customer_id) == 1


def test_details_count_zero_when_no_bookings(sign_up_owner):
    # Behaviour: a Customer with no Booking shows booking_count 0, never None (story 5.5).
    _, business_id, _ = make_shop(sign_up_owner)
    conversation_id = new_chat(business_id)  # a chat Customer, no Booking

    assert details(business_id, conversation_id).booking_count == 0
