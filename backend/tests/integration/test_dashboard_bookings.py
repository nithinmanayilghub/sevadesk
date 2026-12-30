# The bookings reads the Dashboard needs (story 8.1, FR-28, FR-18a):
# - waiting_requests: every LIVE Booking Request, soonest expiry first (the card's countdown).
# - count_confirmed_starting_between: this week's confirmed (or completed) jobs.
# The fixed clock: "now" is Mon 30 Nov 2026 00:00 in India (booking_helpers.py).
import uuid
from datetime import datetime

import pytest
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import HOUR, MON_10, NOW, book, fixed_clock, make_shop, owner_actor

from app.core.db import get_engine
from app.core.errors import Forbidden
from app.core.tenancy import tenant_scope
from app.modules.accounts.schemas import Actor, Role
from app.modules.bookings import service as bookings_service

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name

WEEK_START = MON_10 - 10 * HOUR  # Mon 30 Nov 00:00 India
WEEK_END = WEEK_START + 7 * 24 * HOUR  # Mon 7 Dec 00:00 India


def _waiting(business_id: uuid.UUID, actor: Actor | None = None):
    with Session(get_engine()) as session, tenant_scope(business_id):
        return bookings_service.waiting_requests(session, actor or owner_actor(business_id))


def _week_count(business_id: uuid.UUID, start: datetime, end: datetime) -> int:
    with Session(get_engine()) as session, tenant_scope(business_id):
        return bookings_service.count_confirmed_starting_between(session, owner_actor(business_id), start, end)


def test_waiting_requests_soonest_expiry_first(sign_up_owner):
    _, business_id, service_id = make_shop(sign_up_owner)
    later = book(business_id, service_id, MON_10, "requested", expires_at=NOW + 2 * HOUR)
    sooner = book(business_id, service_id, MON_10 + 2 * HOUR, "requested", expires_at=NOW + HOUR)

    waiting = _waiting(business_id)

    assert [card.booking_id for card in waiting] == [sooner, later]
    first = waiting[0]
    assert first.service_name == "Fan repair"
    assert first.price_paise == 49900
    assert first.timezone == "Asia/Kolkata"
    assert "confirm" in first.actions
    assert first.conversation_id is None  # book() makes a phone-style row with no chat


def test_waiting_requests_skip_expired_and_decided(sign_up_owner):
    _, business_id, service_id = make_shop(sign_up_owner)
    # Still "requested" in the table, but its time is up: the sweep has not run yet.
    book(business_id, service_id, MON_10, "requested", expires_at=NOW - HOUR / 60)
    book(business_id, service_id, MON_10 + HOUR, "declined")
    book(business_id, service_id, MON_10 + 2 * HOUR, "confirmed")
    live = book(business_id, service_id, MON_10 + 3 * HOUR, "requested", expires_at=NOW + HOUR)

    assert [card.booking_id for card in _waiting(business_id)] == [live]


def test_week_count_keeps_confirmed_and_completed(sign_up_owner):
    _, business_id, service_id = make_shop(sign_up_owner)
    for hours, state in [(0, "confirmed"), (1, "completed"), (2, "cancelled")]:
        book(business_id, service_id, MON_10 + hours * HOUR, state)
    book(business_id, service_id, MON_10 + 3 * HOUR, "requested", expires_at=NOW + HOUR)
    book(business_id, service_id, WEEK_END + 10 * HOUR, "confirmed")  # next week
    book(business_id, service_id, WEEK_START - HOUR, "confirmed")  # last week (Sun 23:00)

    assert _week_count(business_id, WEEK_START, WEEK_END) == 2


def test_technician_only_cannot_read_waiting_requests(sign_up_owner):
    _, business_id, _ = make_shop(sign_up_owner)
    owner = owner_actor(business_id)
    technician = Actor(
        user_id=owner.user_id, membership_id=owner.membership_id, business_id=business_id, roles={Role.TECHNICIAN}
    )

    with pytest.raises(Forbidden):
        _waiting(business_id, technician)


def test_jobs_to_do_keeps_only_confirmed_jobs_in_order():
    # bookings owns what "still to do" means: a completed, cancelled or requested job is not.
    from app.modules.bookings.schemas import CalendarBooking

    def job(state: str) -> CalendarBooking:
        return CalendarBooking(
            booking_id=uuid.uuid4(),
            state=state,  # type: ignore[arg-type]
            actions=[],
            starts_at=MON_10,
            ends_at=MON_10 + HOUR,
            price_paise=49900,
            service_name="Fan repair",
            technician_email=None,
            customer_name=None,
            customer_phone=None,
            progress="not_started",
        )

    first, done, cancelled, second = job("confirmed"), job("completed"), job("cancelled"), job("confirmed")

    assert bookings_service.jobs_to_do([first, done, cancelled, second]) == [first, second]
