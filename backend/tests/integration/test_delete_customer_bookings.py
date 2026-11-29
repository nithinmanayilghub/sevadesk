# Deleting a Customer also deletes their Bookings (refactor: the bookings delete door; Story 5.5,
# NFR-8, AR-11, AR-23).
#
# The door is bookings.delete_for_customer: Role check, capacity lock, delete the Bookings, THEN
# inbox's callback deletes inbox's own rows. All in the request's one transaction.
# The bug it fixes: before, a Customer with a Booking could not be deleted (the bookings foreign
# key refused, a 500). And the delete must take the capacity lock FIRST, like every flow that
# touches Bookings (AD-15), so it can never deadlock with a booking from the same chat.
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import MON_10, fixed_clock, make_shop
from tests.integration.conftest import set_owner_roles
from tests.integration.test_inbox_delete_customer import customer_of
from tests.integration.test_inbox_list import new_chat
from tests.integration.test_phone_booking import PHONE_URL, chat_url, phone_body
from tests.integration.test_phone_booking_lock_order import _first, _statements_of

from app.core.db import get_engine
from app.modules.bookings.models import Booking
from app.modules.inbox.models import Conversation, Customer

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name


def _delete_url(customer_id: uuid.UUID) -> str:
    return f"/api/v1/inbox/customers/{customer_id}"


def _count(model, where) -> int:
    with Session(get_engine()) as session:
        return session.scalar(select(func.count()).select_from(model).where(where))


def _chat_with_booking(owner, business_id: uuid.UUID, service_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """A chat Customer with one Booking made from their chat. Returns (customer_id, conversation_id)."""
    conversation_id = new_chat(business_id)
    body = {"service_id": str(service_id), "starts_at": MON_10.isoformat()}
    assert owner.post(chat_url(conversation_id), json=body).status_code == 201
    return customer_of(conversation_id), conversation_id


def test_delete_removes_the_customers_bookings(sign_up_owner):
    # Behaviour: a chat Customer with a Booking is deleted with 204, and no row of theirs remains.
    owner, business_id, service_id = make_shop(sign_up_owner)
    customer_id, conversation_id = _chat_with_booking(owner, business_id, service_id)

    response = owner.delete(_delete_url(customer_id))

    assert response.status_code == 204, response.text
    assert _count(Booking, Booking.customer_id == customer_id) == 0
    assert _count(Conversation, Conversation.id == conversation_id) == 0
    assert _count(Customer, Customer.id == customer_id) == 0


def test_delete_frees_the_customers_slot(sign_up_owner):
    # Behaviour: after the delete, the Slot their Booking held can be booked again.
    owner, business_id, service_id = make_shop(sign_up_owner)
    customer_id, _ = _chat_with_booking(owner, business_id, service_id)
    assert owner.delete(_delete_url(customer_id)).status_code == 204

    assert owner.post(PHONE_URL, json=phone_body(service_id)).status_code == 201


def test_delete_keeps_other_customers_bookings(sign_up_owner):
    # Behaviour: only this Customer's Bookings go; a phone-in Customer's Booking stays.
    owner, business_id, service_id = make_shop(sign_up_owner)
    customer_id, _ = _chat_with_booking(owner, business_id, service_id)
    other = owner.post(PHONE_URL, json=phone_body(service_id, start=MON_10.replace(hour=11)))
    assert other.status_code == 201, other.text

    assert owner.delete(_delete_url(customer_id)).status_code == 204
    assert _count(Booking, Booking.id == uuid.UUID(other.json()["booking_id"])) == 1


def test_delete_takes_the_capacity_lock_before_touching_customers(sign_up_owner):
    # Behaviour: the delete takes the capacity lock first, like every Booking flow (AD-15, AR-23).
    owner, business_id, service_id = make_shop(sign_up_owner)
    customer_id, _ = _chat_with_booking(owner, business_id, service_id)

    statements = _statements_of(lambda: owner.delete(_delete_url(customer_id)), status=204)

    assert _first(statements, "pg_advisory_xact_lock") < _first(statements, "customers"), (
        "the delete touched customers before it took the capacity lock"
    )


def test_technician_only_cannot_delete_and_bookings_stay(sign_up_owner):
    # Behaviour: a Technician-only User gets 403, and nothing is deleted.
    owner, business_id, service_id = make_shop(sign_up_owner)
    customer_id, _ = _chat_with_booking(owner, business_id, service_id)
    set_owner_roles(business_id, ["technician"])

    assert owner.delete(_delete_url(customer_id)).status_code == 403
    assert _count(Booking, Booking.customer_id == customer_id) == 1
