# Story 8.2: the demo activity (chats, a Booking Request, Bookings) fills the Dashboard.
# No test commits: closing the session rolls everything back.
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.orm import Session
from tests.integration.conftest import GOOD_PASSWORD

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.bookings import service as bookings_service
from app.modules.business import service as business_service
from app.modules.demo.chats import seed_activity
from app.modules.demo.data import SEED_BUSINESSES
from app.modules.demo.seed import seed_business
from app.modules.inbox import service as inbox_service

KOLKATA = ZoneInfo("Asia/Kolkata")


def _confirmed_in_next_two_weeks(session, owner) -> int:
    now = business_service.business_clock(session).now
    return bookings_service.count_confirmed_starting_between(session, owner, now, now + timedelta(days=14))


@pytest.mark.parametrize("key", ["solo", "team"])
def test_seed_activity_fills_the_dashboard(migrated_db, job_queue, key):
    with Session(get_engine()) as session:
        seeded = seed_business(session, SEED_BUSINESSES[key], GOOD_PASSWORD)
        seed_activity(session, seeded)
        with tenant_scope(seeded.business_id):
            owner = seeded.owner
            assert len(bookings_service.waiting_requests(session, owner)) == 1
            assert inbox_service.count_needs_human(session, owner).count == 1
            # One booked chat + one phone-in.
            assert _confirmed_in_next_two_weeks(session, owner) == 2
            assert len(inbox_service.list_inbox(session, owner, None, 50).conversations) == 4
    # The seed never asks the AI for a reply.
    assert job_queue.calls == []


def test_seed_activity_late_on_saturday(migrated_db, monkeypatch):
    # Saturday 17:50: no Slot is left today and Sunday is closed, so Bookings land on Monday.
    saturday = datetime(2026, 12, 19, 17, 50, tzinfo=KOLKATA)
    monkeypatch.setattr(business_service, "_now", lambda: saturday)
    with Session(get_engine()) as session:
        seeded = seed_business(session, SEED_BUSINESSES["team"], GOOD_PASSWORD)
        seed_activity(session, seeded)
        with tenant_scope(seeded.business_id):
            monday = datetime(2026, 12, 21, tzinfo=KOLKATA)
            owner = seeded.owner
            # Nothing before Monday; both confirmed Bookings (booked chat + phone-in) on Monday.
            assert bookings_service.count_confirmed_starting_between(session, owner, saturday, monday) == 0
            assert (
                bookings_service.count_confirmed_starting_between(session, owner, monday, monday + timedelta(days=1))
                == 2
            )
            requests = bookings_service.waiting_requests(session, owner)
            assert len(requests) == 1
            assert requests[0].starts_at.astimezone(KOLKATA).date() == monday.date()
