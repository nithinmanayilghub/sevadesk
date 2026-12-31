# booking_totals (story 10.1, FR-35): one read that counts Bookings in groups, for the Owner
# Assistant. A group = the same effective state, Service and Technician. The fixed clock: "now" is
# Mon 30 Nov 2026 00:00 in India.
from datetime import datetime, timedelta

import pytest
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import (
    HOUR,
    MON_10,
    NOW,
    book,
    fixed_clock,
    make_shop,
    member_actor,
    owner_actor,
)
from tests.integration.test_inbox_list import new_chat

from app.core.db import get_engine
from app.core.errors import Forbidden
from app.core.tenancy import tenant_scope
from app.modules.bookings import service as bookings_service
from app.modules.inbox import service as inbox_service

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name

DAY = timedelta(days=1)


def _totals(actor, start: datetime | None = None, end: datetime | None = None):
    with tenant_scope(actor.business_id), Session(get_engine()) as session:
        return bookings_service.booking_totals(session, actor, NOW, start, end)


def test_groups_carry_count_and_price_sum(sign_up_owner):
    _, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "completed")
    book(business_id, service_id, MON_10 + 2 * HOUR, "completed")
    book(business_id, service_id, MON_10 + 4 * HOUR, "cancelled")
    owner = owner_actor(business_id)

    totals = _totals(owner)

    assert {(t.state, t.count, t.price_paise) for t in totals} == {("completed", 2, 99800), ("cancelled", 1, 49900)}
    assert {(t.service_id, t.technician_membership_id) for t in totals} == {(service_id, owner.membership_id)}


def test_overdue_request_counts_as_expired_before_the_sweep(sign_up_owner):
    # The row still says "requested". An open request beside it keeps its own group.
    _, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "requested", expires_at=NOW - HOUR)
    book(business_id, service_id, MON_10, "requested", expires_at=NOW + HOUR)

    totals = _totals(owner_actor(business_id))

    assert {(t.state, t.count, t.technician_membership_id) for t in totals} == {
        ("expired", 1, None),
        ("requested", 1, None),
    }


def test_window_uses_the_slot_start_and_leaves_out_the_end(sign_up_owner):
    _, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10 - HOUR, "completed")  # before: its last minute touches the start
    book(business_id, service_id, MON_10, "completed")  # exactly at the start: in
    book(business_id, service_id, MON_10 + DAY, "completed")  # exactly at the end: out

    totals = _totals(owner_actor(business_id), MON_10, MON_10 + DAY)

    assert sum(t.count for t in totals) == 1


def test_no_limits_count_all_time(sign_up_owner):
    _, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10 - 400 * DAY, "completed")
    book(business_id, service_id, MON_10 + 7 * DAY, "confirmed")

    assert sum(t.count for t in _totals(owner_actor(business_id))) == 2


def test_staff_cannot_read_totals(sign_up_owner, invite_member):
    owner, _, _ = make_shop(sign_up_owner)
    staff = invite_member(owner, ["staff"])

    with pytest.raises(Forbidden):
        _totals(member_actor(staff.membership_id))


def test_new_conversations_without_limits_count_all(sign_up_owner):
    _, business_id, _ = make_shop(sign_up_owner)
    new_chat(business_id)
    new_chat(business_id)

    with tenant_scope(business_id), Session(get_engine()) as session:
        count = inbox_service.count_new_conversations(session, owner_actor(business_id), None, None)

    assert count == 2
