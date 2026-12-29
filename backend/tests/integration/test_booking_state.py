# Cancel and complete a Booking (story 5.3, FR-27, AR-14, AR-15).
# Only a confirmed Booking may move, and only to cancelled or completed. Each move is ONE
# guarded UPDATE ("... WHERE state = 'confirmed'"), so a second change finds nothing to change
# and is refused with a clear 409.
#
# Most tests run at the service level: each "request" is one transaction that commits at the
# end, like a real request does (AD-15).
import threading
import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import HOUR, MON_10, NOW, book, fixed_clock, make_shop, new_customer, owner_actor
from tests.integration.conftest import assert_not_found, set_owner_roles

from app.core.db import get_engine
from app.core.errors import NotFound
from app.core.tenancy import tenant_scope
from app.modules.bookings import service as bookings_service
from app.modules.bookings.models import Booking
from app.modules.bookings.repository import BookingRepository
from app.modules.bookings.schemas import BookingChoice, BookingFor, BookingOut
from app.modules.bookings.service import BookingStateChanged
from app.modules.business import service as business_service

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name

Move = Callable[..., BookingOut]  # cancel_booking or complete_booking
CANCEL: Move = bookings_service.cancel_booking
COMPLETE: Move = bookings_service.complete_booking


def _run(business_id: uuid.UUID, move: Move, booking_id: uuid.UUID) -> BookingOut:
    """One "request" by the Owner: move the Booking, then commit."""
    with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
        return move(session, owner_actor(business_id), booking_id)


def _row(business_id: uuid.UUID, booking_id: uuid.UUID) -> Booking:
    """The Booking as the database has it now."""
    with Session(get_engine()) as session, tenant_scope(business_id):
        return session.get(Booking, booking_id)


def _state(business_id: uuid.UUID, booking_id: uuid.UUID) -> str:
    return _row(business_id, booking_id).state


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


def test_complete_saves_the_time(sign_up_owner):
    # Behaviour: Complete saves WHEN the job was done; the Owner Assistant needs it (Story 9.2, FR-35).
    _, business_id, service_id = make_shop(sign_up_owner)
    booking_id = book(business_id, service_id, MON_10, "confirmed")

    _run(business_id, COMPLETE, booking_id)

    assert _row(business_id, booking_id).completed_at == NOW


def test_cancel_saves_no_completed_time(sign_up_owner):
    # Behaviour: a cancelled job was never done, so it has no completed time.
    _, business_id, service_id = make_shop(sign_up_owner)
    booking_id = book(business_id, service_id, MON_10, "confirmed")

    _run(business_id, CANCEL, booking_id)

    assert _row(business_id, booking_id).completed_at is None


def test_second_complete_keeps_the_first_time(sign_up_owner, monkeypatch):
    # Behaviour: a refused second Complete, one hour later, does not change the saved time.
    _, business_id, service_id = make_shop(sign_up_owner)
    booking_id = book(business_id, service_id, MON_10, "confirmed")
    _run(business_id, COMPLETE, booking_id)

    monkeypatch.setattr(business_service, "_now", lambda: NOW + HOUR)
    with pytest.raises(BookingStateChanged):
        _run(business_id, COMPLETE, booking_id)

    assert _row(business_id, booking_id).completed_at == NOW


def test_a_refused_move_names_the_real_state(sign_up_owner):
    # Behaviour: the session holds an OLD copy of the row (confirmed), but the database says
    # cancelled. The refusal must name the database state, not the old copy.
    _, business_id, service_id = make_shop(sign_up_owner)
    booking_id = book(business_id, service_id, MON_10, "confirmed")

    with Session(get_engine()) as session, tenant_scope(business_id):
        old_copy = session.get(Booking, booking_id)
        session.execute(text("UPDATE bookings SET state = 'cancelled' WHERE id = :id"), {"id": booking_id})
        assert old_copy.state == "confirmed"  # the raw SQL did not touch the copy

        with pytest.raises(BookingStateChanged) as refused:
            bookings_service._move_locked(session, BookingRepository(session), booking_id, "complete", NOW)

    assert "cancelled" in refused.value.message


def test_requested_booking_is_refused(sign_up_owner):
    # Behaviour: only a confirmed Booking may be cancelled (AR-15). A request is not one.
    _, business_id, service_id = make_shop(sign_up_owner)
    booking_id = book(business_id, service_id, MON_10, "requested", expires_at=NOW + HOUR)

    with pytest.raises(BookingStateChanged):
        _run(business_id, CANCEL, booking_id)
    assert _state(business_id, booking_id) == "requested"


def test_cancel_and_complete_at_once_one_wins(sign_up_owner):
    # Behaviour: two changes at the same moment -> exactly one wins, the other gets a 409 (AR-14).
    # Same trick as test_booking_race.py: session 1 cancels and does NOT commit; a thread tries
    # to complete; it must wait; then session 1 commits and the thread finishes.
    _, business_id, service_id = make_shop(sign_up_owner)
    booking_id = book(business_id, service_id, MON_10, "confirmed")
    actor = owner_actor(business_id)
    result: dict = {}

    def complete_in_thread() -> None:
        try:
            result["out"] = _run(business_id, COMPLETE, booking_id)
        except Exception as error:  # noqa: BLE001 - the test reads the error below
            result["error"] = error

    with Session(get_engine()) as first, tenant_scope(business_id):
        first.begin()
        CANCEL(first, actor, booking_id)  # not committed yet
        thread = threading.Thread(target=complete_in_thread)
        thread.start()
        thread.join(timeout=1)
        waited = thread.is_alive()  # still running = waiting for session 1
        first.commit()
    thread.join(timeout=10)

    assert not thread.is_alive(), "session 2 never finished"
    assert waited, "session 2 did not wait for session 1"
    assert isinstance(result.get("error"), BookingStateChanged), result
    assert _state(business_id, booking_id) == "cancelled"


def test_unknown_booking_is_404(sign_up_owner):
    # Behaviour: an id we do not have gives 404, not 409.
    _, business_id, _ = make_shop(sign_up_owner)
    with pytest.raises(NotFound):
        _run(business_id, CANCEL, uuid.uuid7())


# --- Over HTTP (the routes in bookings/router.py) -------------------------------------------


def _url(booking_id: uuid.UUID, action: str) -> str:
    return f"/api/v1/bookings/{booking_id}/{action}"


def test_owner_cancels_over_http(sign_up_owner):
    # Behaviour: POST .../cancel gives 200 and the cancelled Booking.
    owner, business_id, service_id = make_shop(sign_up_owner)
    booking_id = book(business_id, service_id, MON_10, "confirmed")
    response = owner.post(_url(booking_id, "cancel"))
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "cancelled"
    assert response.json()["actions"] == []  # a cancelled job cannot move again


def test_staff_completes_over_http(sign_up_owner, invite_member):
    # Behaviour: Staff have Inbox access, so they may complete a Booking (FR-27).
    owner, business_id, service_id = make_shop(sign_up_owner)
    booking_id = book(business_id, service_id, MON_10, "confirmed")  # before the invite: one member
    staff = invite_member(owner, ["staff"])
    response = staff.client.post(_url(booking_id, "complete"))
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "completed"


def test_second_cancel_gives_409_with_message(sign_up_owner):
    # Behaviour: the User gets a clear message when the state already changed (AR-14).
    owner, business_id, service_id = make_shop(sign_up_owner)
    booking_id = book(business_id, service_id, MON_10, "confirmed")
    assert owner.post(_url(booking_id, "cancel")).status_code == 200
    response = owner.post(_url(booking_id, "cancel"))
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "booking_state_changed"
    assert "cancelled" in error["message"]


def test_technician_only_gets_403(sign_up_owner):
    # Behaviour: a Technician-only User may not change Bookings, and a 403 never says if an id exists.
    owner, business_id, service_id = make_shop(sign_up_owner)
    booking_id = book(business_id, service_id, MON_10, "confirmed")
    set_owner_roles(business_id, ["technician"])
    assert owner.post(_url(booking_id, "cancel")).status_code == 403
    assert owner.post(_url(uuid.uuid7(), "complete")).status_code == 403
    assert _state(business_id, booking_id) == "confirmed"


def test_unknown_id_over_http_is_404(sign_up_owner):
    # Behaviour: an Owner posts with a random id; the API gives our own 404, not a 500.
    owner, _, _ = make_shop(sign_up_owner)
    response = owner.post(_url(uuid.uuid7(), "complete"))
    assert_not_found(response)
