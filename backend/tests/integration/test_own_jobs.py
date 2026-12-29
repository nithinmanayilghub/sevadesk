# The Jobs page read (Story 9.1, FR-32): bookings.list_own_jobs.
# - Only confirmed Bookings assigned to the person who asks, for EVERY Role. The Calendar is
#   different: there, Owner and Staff see the whole team's jobs.
# - Today and the next 7 days on the Business clock, plus every older job still confirmed.
# - The Customer facts come through the caller's callback (bookings never imports inbox).
#
# The shop and the fixed clock come from booking_helpers: "now" = Mon 30 Nov 2026 00:00 IST.
# In UTC that is still 29 Nov, so a "today" taken from the server's date fails these tests.
import uuid
from datetime import datetime, timedelta

import pytest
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

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.accounts.schemas import Actor, Role
from app.modules.bookings import service as bookings_service
from app.modules.bookings.models import Booking
from app.modules.bookings.schemas import CustomerFacts, JobsOut

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name


class FakeCustomers:
    """Stands in for inbox's lookup. Remembers which ids it was asked for."""

    def __init__(self, name: str | None = "Asha", phone: str | None = "+919876543210"):
        self.facts = CustomerFacts(name=name, phone=phone)
        self.asked: set[uuid.UUID] | None = None  # None = never called

    def __call__(self, ids: set[uuid.UUID]) -> dict[uuid.UUID, CustomerFacts]:
        self.asked = ids
        return dict.fromkeys(ids, self.facts)


def own_jobs(actor: Actor, customers: FakeCustomers | None = None) -> JobsOut:
    with Session(get_engine()) as session, tenant_scope(actor.business_id):
        return bookings_service.list_own_jobs(session, actor, customers or FakeCustomers())


def ids(result: JobsOut) -> list[uuid.UUID]:
    return [job.booking_id for job in result.jobs]


def test_window_is_today_plus_seven_days_on_business_clock(sign_up_owner):
    # Behaviour: today is Mon 30 Nov, so the last day is Mon 7 Dec. 23:30 that day is in;
    # 00:00 the next day is out. Earliest first.
    _, business_id, service_id = make_shop(sign_up_owner)
    last_minute = book(business_id, service_id, datetime(2026, 12, 7, 23, 30, tzinfo=TZ), "confirmed")
    book(business_id, service_id, datetime(2026, 12, 8, 0, 0, tzinfo=TZ), "confirmed")
    monday = book(business_id, service_id, MON_10, "confirmed")

    result = own_jobs(owner_actor(business_id))

    assert ids(result) == [monday, last_minute]
    assert result.timezone == "Asia/Kolkata"


def test_older_confirmed_job_stays_first(sign_up_owner):
    # Behaviour: a job from 9 days ago that nobody completed is still work to do.
    _, business_id, service_id = make_shop(sign_up_owner)
    monday = book(business_id, service_id, MON_10, "confirmed")
    old_job = book(business_id, service_id, MON_10 - timedelta(days=9), "confirmed")

    assert ids(own_jobs(owner_actor(business_id))) == [old_job, monday]


@pytest.mark.parametrize("state", ["requested", "declined", "expired", "completed", "cancelled"])
def test_other_states_are_not_listed(sign_up_owner, state):
    # Behaviour: only confirmed jobs. This member IS the Technician on the row, so only the
    # state can keep it out.
    _, business_id, service_id = make_shop(sign_up_owner)
    owner = owner_actor(business_id)
    expires_at = NOW + HOUR if state == "requested" else None
    book(business_id, service_id, MON_10, state, technician_id=owner.membership_id, expires_at=expires_at)
    customers = FakeCustomers()

    assert ids(own_jobs(owner, customers)) == []
    assert customers.asked is None  # no jobs: no Customer lookup


def test_owner_sees_only_their_own_jobs(sign_up_owner, invite_member):
    # Behaviour: the Owner gets their own jobs here, not the whole team's.
    owner_client, business_id, service_id = make_shop(sign_up_owner)
    tech = invite_member(owner_client, ["technician"])
    owner = owner_actor(business_id)
    owners_job = book(business_id, service_id, MON_10, "confirmed", technician_id=owner.membership_id)
    book(business_id, service_id, MON_10, "confirmed", technician_id=tech.membership_id)

    assert ids(own_jobs(owner)) == [owners_job]


def test_staff_technician_sees_only_their_own_jobs(sign_up_owner, invite_member):
    # Behaviour: Staff + Technician also gets only their own (on the Calendar, Staff sees all).
    owner_client, business_id, service_id = make_shop(sign_up_owner)
    member = invite_member(owner_client, ["staff", "technician"])
    book(business_id, service_id, MON_10, "confirmed", technician_id=owner_actor(business_id).membership_id)
    members_job = book(business_id, service_id, MON_10, "confirmed", technician_id=member.membership_id)

    actor = member_actor(member.membership_id)
    assert actor.roles == {Role.STAFF, Role.TECHNICIAN}
    assert ids(own_jobs(actor)) == [members_job]


def test_second_technician_job_never_reaches_first(sign_up_owner, invite_member):
    # Behaviour: another Technician's job is not listed, and its Customer is never looked up.
    owner_client, business_id, service_id = make_shop(sign_up_owner)
    first = invite_member(owner_client, ["technician"])
    second = invite_member(owner_client, ["technician"])
    mine = book(business_id, service_id, MON_10, "confirmed", technician_id=first.membership_id)
    book(business_id, service_id, MON_10, "confirmed", technician_id=second.membership_id)
    with Session(get_engine()) as session:
        my_customer = session.get_one(Booking, mine).customer_id
    customers = FakeCustomers()

    assert ids(own_jobs(member_actor(first.membership_id), customers)) == [mine]
    assert customers.asked == {my_customer}


def test_job_carries_every_detail(sign_up_owner):
    # Behaviour: a job holds all a Technician needs: when, what, who, where, the problem, the Price.
    _, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "confirmed", address="12 MG Road, Pune", problem="Fan noise")

    [job] = own_jobs(owner_actor(business_id)).jobs

    assert (job.starts_at, job.ends_at) == (MON_10, MON_10 + HOUR)
    assert (job.service_name, job.price_paise) == ("Fan repair", 49900)
    assert (job.customer_name, job.customer_phone) == ("Asha", "+919876543210")
    assert (job.address, job.problem) == ("12 MG Road, Pune", "Fan noise")


def test_missing_details_stay_none(sign_up_owner):
    # Behaviour: nothing saved = None, never a made-up text. The page writes "Not given".
    _, business_id, service_id = make_shop(sign_up_owner)
    book(business_id, service_id, MON_10, "confirmed")

    [job] = own_jobs(owner_actor(business_id), FakeCustomers(name=None, phone=None)).jobs

    assert (job.customer_name, job.customer_phone, job.address, job.problem) == (None, None, None, None)


def test_jobs_carry_progress_and_possible_steps(sign_up_owner):
    # Behaviour (Story 9.2): each job says how far it is and what may be tapped. The page holds
    # no rules. A job of tomorrow has no steps yet.
    _, business_id, service_id = make_shop(sign_up_owner)
    actor = owner_actor(business_id)
    moving = book(business_id, service_id, MON_10, "confirmed")
    book(business_id, service_id, MON_10 + 2 * HOUR, "confirmed")
    book(business_id, service_id, MON_10 + timedelta(days=1), "confirmed")
    with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
        bookings_service.save_own_step(session, actor, moving, "on_the_way")

    assert [(job.progress, job.steps) for job in own_jobs(actor).jobs] == [
        ("on_the_way", ["started", "done"]),
        ("not_started", ["on_the_way", "started", "done"]),
        ("not_started", []),
    ]
