# Booking status (refactor after Epic 5, AD-9): the "live" rule has two forms. is_live is SQL,
# for counts (the Slot list, the recount). status_of is Python, for what screens show. Both
# live in bookings/status.py; this test proves they agree on every state, at the same moment.
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import HOUR, MON_10, NOW, book, fixed_clock, make_shop

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.bookings.models import Booking
from app.modules.bookings.status import LIVE_STATES, is_expired, is_live, status_of

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name

CASES = [
    ("confirmed", None),
    ("requested", NOW + HOUR),  # still waiting: live
    ("requested", NOW),  # expires right now: not live
    ("requested", NOW - HOUR),  # expired, not swept yet: not live
    ("expired", NOW - HOUR),
    ("declined", None),
    ("cancelled", None),
    ("completed", None),
]


def test_sql_and_python_agree_on_live(sign_up_owner):
    # Behaviour: is_live (SQL) and status_of (Python) pick the same Bookings as live.
    _, business_id, service_id = make_shop(sign_up_owner)
    for offset, (state, expires_at) in enumerate(CASES):
        book(business_id, service_id, MON_10 + offset * HOUR, state, expires_at=expires_at)

    with Session(get_engine()) as session, tenant_scope(business_id):
        ours = select(Booking).where(Booking.business_id == business_id)
        live_in_sql = set(session.scalars(ours.where(is_live(NOW)).with_only_columns(Booking.id)))
        live_in_python = {row.id for row in session.scalars(ours) if status_of(row, NOW, []).state in LIVE_STATES}

    assert live_in_sql == live_in_python
    assert len(live_in_sql) == 2  # the confirmed one, and the request that still waits


def test_sql_and_python_agree_on_overdue_requests(sign_up_owner):
    # Behaviour: is_expired (SQL, the sweep's rule) picks exactly the requests that status_of
    # (Python, the screens' rule) calls "expired" while their row still says 'requested' (Story 6.9).
    _, business_id, service_id = make_shop(sign_up_owner)
    for offset, (state, expires_at) in enumerate(CASES):
        book(business_id, service_id, MON_10 + offset * HOUR, state, expires_at=expires_at)

    with Session(get_engine()) as session, tenant_scope(business_id):
        ours = select(Booking).where(Booking.business_id == business_id)
        overdue_in_sql = set(session.scalars(ours.where(is_expired(NOW)).with_only_columns(Booking.id)))
        overdue_in_python = {
            row.id
            for row in session.scalars(ours)
            if row.state == "requested" and status_of(row, NOW, []).state == "expired"
        }

    assert overdue_in_sql == overdue_in_python
    assert len(overdue_in_sql) == 2  # expires right now, and expired an hour ago
