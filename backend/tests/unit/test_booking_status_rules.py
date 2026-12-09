# Booking status (refactor after Epic 5, AD-9, AR-15): what a Booking IS right now, and what a
# person MAY DO to it. One table of cases, no database: status_of is pure.
from datetime import UTC, datetime, timedelta

import pytest

from app.modules.accounts.schemas import Permission
from app.modules.bookings.models import Booking
from app.modules.bookings.status import status_of

NOW = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)
TEAM = [Permission.USE_INBOX_AND_BOOKINGS, Permission.SEE_OWN_BOOKINGS]  # Owner or Staff
TECHNICIAN = [Permission.SEE_OWN_BOOKINGS]


@pytest.mark.parametrize(
    ("state", "expires_at", "permissions", "expected_state", "expected_actions"),
    [
        ("confirmed", None, TEAM, "confirmed", ("cancel", "complete")),
        ("confirmed", None, TECHNICIAN, "confirmed", ()),  # sees the job, may not move it
        ("requested", NOW + HOUR, TEAM, "requested", ("confirm", "change", "decline")),  # Story 6.8
        ("requested", NOW, TEAM, "expired", ()),  # at its expiry moment it is expired (is_live: >)
        ("requested", NOW - HOUR, TEAM, "expired", ()),  # past expiry, not swept yet
        ("expired", NOW - HOUR, TEAM, "expired", ()),
        ("declined", None, TEAM, "declined", ()),
        ("cancelled", None, TEAM, "cancelled", ()),
        ("completed", None, TEAM, "completed", ()),
    ],
)
def test_status_of(state, expires_at, permissions, expected_state, expected_actions):
    # Behaviour: the effective state, and only the moves this person may make from it.
    status = status_of(Booking(state=state, expires_at=expires_at), NOW, permissions)
    assert (status.state, status.actions) == (expected_state, expected_actions)
