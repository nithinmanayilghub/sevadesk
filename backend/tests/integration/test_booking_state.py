# Cancel and complete a Booking (story 5.3, FR-27, AR-14, AR-15).
# Only a confirmed Booking may move, and only to cancelled or completed. Each move is ONE
# guarded UPDATE ("... WHERE state = 'confirmed'"), so a second change finds nothing to change
# and is refused with a clear 409.
#
# Most tests run at the service level: each "request" is one transaction that commits at the
# end, like a real request does (AD-15).
import uuid
from collections.abc import Callable

import pytest
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import HOUR, MON_10, NOW, book, fixed_clock, make_shop, new_customer, owner_actor

from app.core.db import get_engine
from app.core.errors import NotFound
from app.core.tenancy import tenant_scope
from app.modules.bookings import service as bookings_service
from app.modules.bookings.models import Booking
from app.modules.bookings.schemas import BookingChoice, BookingFor, BookingOut
from app.modules.bookings.service import BookingStateChanged

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name

Move = Callable[..., BookingOut]  # cancel_booking or complete_booking
CANCEL: Move = bookings_service.cancel_booking
COMPLETE: Move = bookings_service.complete_booking


def _run(business_id: uuid.UUID, move: Move, booking_id: uuid.UUID) -> BookingOut:
    """One "request" by the Owner: move the Booking, then commit."""
    with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
        return move(session, owner_actor(business_id), booking_id)


def _state(business_id: uuid.UUID, booking_id: uuid.UUID) -> str:
    with Session(get_engine()) as session, tenant_scope(business_id):
        return session.get(Booking, booking_id).state


def _free_starts(business_id: uuid.UUID, service_id: uuid.UUID) -> set:
    with Session(get_engine()) as session, tenant_scope(business_id):
        slots = bookings_service.list_free_slots(session, owner_actor(business_id), service_id).slots
    return {slot.start for slot in slots}


def test_cancel_frees_the_slot(sign_up_owner):
    # Behaviour: a cancelled Booking stops holding its Slot (FR-27).
    _, business_id, service_id = make_shop(sign_up_owner)  # one Technician: MON_10 has room for 1 job
    booking_id = book(business_id, service_id, MON_10, "confirmed")
    assert MON_10 not in _free_starts(business_id, service_id)

    assert _run(business_id, CANCEL, booking_id).state == "cancelled"

    assert MON_10 in _free_starts(business_id, service_id)


def test_cancelled_slot_can_be_booked_again(sign_up_owner):
    # Behaviour: the freed Slot and its Technician take a new Booking.
    _, business_id, service_id = make_shop(sign_up_owner)
    _run(business_id, CANCEL, book(business_id, service_id, MON_10, "confirmed"))
    customer_id = new_customer(business_id)

    with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
        again = bookings_service.book_for_customer(
            session,
            owner_actor(business_id),
            BookingChoice(service_id=service_id, starts_at=MON_10),
            lambda: BookingFor(customer_id=customer_id),
        )
    assert again.state == "confirmed"


def test_complete_marks_completed(sign_up_owner):
    # Behaviour: Complete moves a confirmed Booking to completed (FR-27).
    _, business_id, service_id = make_shop(sign_up_owner)
    booking_id = book(business_id, service_id, MON_10, "confirmed")

    assert _run(business_id, COMPLETE, booking_id).state == "completed"
    assert _state(business_id, booking_id) == "completed"


@pytest.mark.parametrize(
    ("first", "second", "after_first"),
    [
        (CANCEL, CANCEL, "cancelled"),
        (CANCEL, COMPLETE, "cancelled"),
        (COMPLETE, CANCEL, "completed"),
        (COMPLETE, COMPLETE, "completed"),
    ],
)
def test_second_change_is_refused(sign_up_owner, first, second, after_first):
    # Behaviour: a cancelled or completed Booking never changes again; the User gets a 409.
    _, business_id, service_id = make_shop(sign_up_owner)
    booking_id = book(business_id, service_id, MON_10, "confirmed")
    _run(business_id, first, booking_id)

    with pytest.raises(BookingStateChanged) as refused:
        _run(business_id, second, booking_id)

    assert refused.value.status_code == 409
    assert after_first in refused.value.message
    assert _state(business_id, booking_id) == after_first


def test_requested_booking_is_refused(sign_up_owner):
    # Behaviour: only a confirmed Booking may be cancelled (AR-15). A request is not one.
    _, business_id, service_id = make_shop(sign_up_owner)
    booking_id = book(business_id, service_id, MON_10, "requested", expires_at=NOW + HOUR)

    with pytest.raises(BookingStateChanged):
        _run(business_id, CANCEL, booking_id)
    assert _state(business_id, booking_id) == "requested"


def test_unknown_booking_is_404(sign_up_owner):
    # Behaviour: an id we do not have gives 404, not 409.
    _, business_id, _ = make_shop(sign_up_owner)
    with pytest.raises(NotFound):
        _run(business_id, CANCEL, uuid.uuid7())
