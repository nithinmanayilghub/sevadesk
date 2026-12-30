# The Calendar read (story 5.4, FR-26, AR-7): bookings.list_calendar.
# - The window is on the Business clock: one day, or Monday to Sunday of that day's week.
# - A Booking shows on the day it STARTS (start <= starts_at < end).
# - A Technician-only User gets only their own jobs; Owner and Staff get all of them.
# - Names come from their owners: Service (business), Technician email (accounts), and the
#   Customer through the caller's callback (bookings never imports inbox).
#
# The shop and the fixed clock come from booking_helpers: "now" = Mon 30 Nov 2026 00:00 IST.
import uuid
from datetime import date, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import (
    HOUR,
    MON_10,
    NOW,
    TZ,
    book,
    fixed_clock,
    make_shop,
    member_actor,
    owner_actor,
)
from tests.integration.test_booking_requests import sql

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.accounts.models import Membership, User
from app.modules.accounts.schemas import Actor, Role
from app.modules.bookings import service as bookings_service
from app.modules.bookings.models import Booking
from app.modules.bookings.schemas import CalendarOut, CustomerFacts

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name

MON = date(2026, 11, 30)
TUE_10 = MON_10 + 24 * HOUR


class FakeCustomers:
    """Stands in for inbox's lookup. Remembers which ids it was asked for."""

    def __init__(self):
        self.asked: set[uuid.UUID] | None = None

    def __call__(self, ids: set[uuid.UUID]) -> dict[uuid.UUID, CustomerFacts]:
        self.asked = ids
        return {customer_id: CustomerFacts(name="Asha", phone="9876543210") for customer_id in ids}


def _calendar(
    business_id: uuid.UUID, view: str, day: date | None, actor: Actor | None = None, customers=None
) -> CalendarOut:
    with Session(get_engine()) as session, tenant_scope(business_id):
        return bookings_service.list_calendar(
            session, actor or owner_actor(business_id), view, day, customers or FakeCustomers()
        )


def _ids(calendar: CalendarOut) -> list[uuid.UUID]:
    return [row.booking_id for row in calendar.bookings]


def _customer_of(booking_id: uuid.UUID) -> uuid.UUID:
    with Session(get_engine()) as session:
        return session.get(Booking, booking_id).customer_id


def test_day_view_shows_that_day_only(sign_up_owner):
    # Behaviour: the day view holds only the jobs that start on that day.
    _, business_id, service_id = make_shop(sign_up_owner)
    monday = book(business_id, service_id, MON_10, "confirmed")
    book(business_id, service_id, TUE_10, "confirmed")

    calendar = _calendar(business_id, "day", MON)

    assert _ids(calendar) == [monday]
    assert (calendar.start, calendar.days, calendar.timezone) == (MON, 1, "Asia/Kolkata")


def test_week_view_runs_monday_to_sunday(sign_up_owner):
    # Behaviour: any day of a week gives that week, from its Monday.
    _, business_id, service_id = make_shop(sign_up_owner)
    monday = book(business_id, service_id, MON_10, "confirmed")
    tuesday = book(business_id, service_id, TUE_10, "confirmed")

    calendar = _calendar(business_id, "week", date(2026, 12, 2))  # a Wednesday

    assert (calendar.start, calendar.days) == (MON, 7)
    assert calendar.day == date(2026, 12, 2)  # the asked-for day, so the page can move from it
    assert _ids(calendar) == [monday, tuesday]  # earliest first


def test_missing_day_means_business_today(sign_up_owner):
    # Behaviour: no day = the Business's today (bookings' own clock), not the server's date.
    _, business_id, _ = make_shop(sign_up_owner)
    calendar = _calendar(business_id, "day", None)
    assert (calendar.start, calendar.day) == (MON, MON)


def test_late_sunday_job_stays_in_its_week(sign_up_owner):
    # Behaviour: a job that starts Sun 23:30 and runs past midnight shows on its start day only.
    _, business_id, service_id = make_shop(sign_up_owner)
    late = book(business_id, service_id, datetime(2026, 12, 6, 23, 30, tzinfo=TZ), "confirmed")

    assert _ids(_calendar(business_id, "week", date(2026, 12, 6))) == [late]
    assert _ids(_calendar(business_id, "week", date(2026, 12, 7))) == []
    assert _ids(_calendar(business_id, "day", date(2026, 12, 7))) == []


def test_midnight_job_is_on_the_next_day_only(sign_up_owner):
    # Behaviour: the window end is OUTSIDE (starts_at < end), so a job at 00:00 sits on one day.
    _, business_id, service_id = make_shop(sign_up_owner)
    midnight = book(business_id, service_id, datetime(2026, 12, 1, 0, 0, tzinfo=TZ), "confirmed")  # Tue 00:00

    assert _ids(_calendar(business_id, "day", MON)) == []  # Monday's window ends at Tue 00:00 (outside)
    assert _ids(_calendar(business_id, "day", date(2026, 12, 1))) == [midnight]  # Tuesday


def test_names_are_filled_in(sign_up_owner):
    # Behaviour: each job carries its Service name, Technician email, and Customer facts.
    _, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "confirmed")
    with Session(get_engine()) as session:
        owner_email = session.scalar(
            select(User.email)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.business_id == business_id)
        )

    [row] = _calendar(business_id, "day", MON).bookings

    assert row.service_name == "Fan repair"
    assert row.technician_email == owner_email
    assert (row.customer_name, row.customer_phone) == ("Asha", "9876543210")
    assert (row.state, row.price_paise) == ("confirmed", 49900)


def test_deactivated_service_keeps_its_name(sign_up_owner):
    # Behaviour: an old job keeps its Service name after the Service is switched off.
    owner, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "confirmed")
    off = owner.put(
        f"/api/v1/services/{service_id}",
        json={"name": "Fan repair", "duration_minutes": 60, "price_paise": 49900, "is_active": False},
    )
    assert off.status_code == 200, off.text

    [row] = _calendar(business_id, "day", MON).bookings
    assert row.service_name == "Fan repair"


def test_cancelled_jobs_still_show(sign_up_owner):
    # Behaviour: a cancelled job stays on the Calendar, so the team sees what happened.
    _, business_id, service_id = make_shop(sign_up_owner)
    booking_id = book(business_id, service_id, MON_10, "cancelled")

    [row] = _calendar(business_id, "day", MON).bookings
    assert (row.booking_id, row.state) == (booking_id, "cancelled")


def test_each_job_carries_its_status_and_actions(sign_up_owner):
    # Behaviour: a job comes with its state RIGHT NOW and the moves this person may make.
    # A request past its expiry shows as expired, even before the sweep writes it.
    _, business_id, service_id = make_shop(sign_up_owner)
    confirmed = book(business_id, service_id, MON_10, "confirmed")
    old_request = book(business_id, service_id, MON_10 + 2 * HOUR, "requested", expires_at=NOW - HOUR)

    rows = {row.booking_id: row for row in _calendar(business_id, "day", MON).bookings}

    assert (rows[confirmed].state, rows[confirmed].actions) == ("confirmed", ["cancel", "complete"])
    assert (rows[old_request].state, rows[old_request].actions) == ("expired", [])


def test_technician_gets_no_actions(sign_up_owner, invite_member):
    # Behaviour: a Technician-only User sees their job, but may not cancel or complete it.
    owner, business_id, service_id = make_shop(sign_up_owner)
    tech = invite_member(owner, ["technician"])
    book(business_id, service_id, MON_10, "confirmed", technician_id=tech.membership_id)

    [row] = _calendar(business_id, "day", MON, member_actor(tech.membership_id)).bookings
    assert row.actions == []


def test_technician_only_sees_own_jobs(sign_up_owner, invite_member):
    # Behaviour: a Technician-only User gets only their own jobs, and inbox is asked only for
    # THOSE Customers (so no other job's name or phone ever reaches them).
    owner, business_id, service_id = make_shop(sign_up_owner)
    tech = invite_member(owner, ["technician"])
    owners_job = book(
        business_id, service_id, MON_10, "confirmed", technician_id=owner_actor(business_id).membership_id
    )
    techs_job = book(business_id, service_id, MON_10, "confirmed", technician_id=tech.membership_id)
    customers = FakeCustomers()

    calendar = _calendar(business_id, "day", MON, member_actor(tech.membership_id), customers)

    assert _ids(calendar) == [techs_job]
    assert customers.asked == {_customer_of(techs_job)}
    assert owners_job not in _ids(calendar)


def test_staff_and_technician_sees_all(sign_up_owner, invite_member):
    # Behaviour: Staff may approve Bookings, so Staff + Technician sees every job (Staff wins).
    owner, business_id, service_id = make_shop(sign_up_owner)
    member = invite_member(owner, ["staff", "technician"])
    owners_job = book(
        business_id, service_id, MON_10, "confirmed", technician_id=owner_actor(business_id).membership_id
    )
    members_job = book(business_id, service_id, MON_10, "confirmed", technician_id=member.membership_id)

    actor = member_actor(member.membership_id)
    assert actor.roles == {Role.STAFF, Role.TECHNICIAN}
    assert set(_ids(_calendar(business_id, "day", MON, actor))) == {owners_job, members_job}


def test_each_job_carries_its_progress(sign_up_owner):
    # Behaviour (Story 9.3): the team sees how far the Technician is, on the same row as the state.
    _, business_id, service_id = make_shop(sign_up_owner)
    waiting = book(business_id, service_id, MON_10, "confirmed")
    moving = book(business_id, service_id, MON_10 + 2 * HOUR, "confirmed")
    sql("UPDATE bookings SET on_the_way_at = :t WHERE id = :b", t=NOW, b=moving)

    rows = {row.booking_id: row for row in _calendar(business_id, "day", MON).bookings}

    assert (rows[waiting].progress, rows[moving].progress) == ("not_started", "on_the_way")
