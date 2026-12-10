# The expiry sweep (Story 6.9, AR-14, AR-22, AR-6): bookings/expiry.py.
#
# "Expired" is already worked out on read (status.py). The hourly sweep only WRITES it down:
# state = 'expired', with one guarded UPDATE per Business, and it bumps each chat's version so
# an open Chat Page reads Postgres again.
#
# The shop (booking_helpers): "now" fixed at Mon 30 Nov 2026 00:00 IST. A request is open for
# 12 h, so after move_clock(NOW + 13 h) it is due.
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import HOUR, MON_10, NOW, book, fixed_clock, make_shop  # noqa: F401
from tests.integration.test_booking_requests import ready_chat, request, sql
from tests.integration.test_booking_versions import _version
from tests.integration.test_inbox_list import page
from tests.integration.test_price_quotes import accept, move_clock, quote
from tests.integration.test_request_decisions import decline

from app.core.db import get_engine
from app.core.tenancy import SystemScopeRequired
from app.modules.bookings import expiry
from app.modules.bookings.models import Booking
from app.modules.bookings.repository import businesses_with_due_requests

pytestmark = pytest.mark.usefixtures("fixed_clock")

DUE = NOW + timedelta(hours=13)  # past every request made at NOW (open for 12 h)


def state_of(booking_id: uuid.UUID) -> str:
    with Session(get_engine()) as session:
        return session.scalars(select(Booking.state).where(Booking.id == booking_id)).one()


def chat_request(business_id, service_id, start):
    """A request from a fresh chat, made at the current clock. Returns (chat, booking_id)."""
    chat, quote_id = ready_chat(business_id, service_id)
    return chat, request(business_id, chat, quote_id, start).booking_id


def test_sweep_marks_only_due_requests_expired(sign_up_owner, monkeypatch):
    # Behaviour: only a request past expires_at becomes 'expired'; an open one and a confirmed one stay.
    _, business_id, service_id = make_shop(sign_up_owner)
    _, due = chat_request(business_id, service_id, MON_10 + timedelta(days=1))
    confirmed = book(business_id, service_id, MON_10 + timedelta(days=3), "confirmed", expires_at=NOW - HOUR)
    move_clock(monkeypatch, NOW + timedelta(hours=6))
    _, still_open = chat_request(business_id, service_id, MON_10 + timedelta(days=2))  # open until NOW + 18 h
    move_clock(monkeypatch, DUE)

    assert expiry.expire_business(business_id) == 1

    assert (state_of(due), state_of(still_open), state_of(confirmed)) == ("expired", "requested", "confirmed")


def test_sweep_bumps_the_chat_version(sign_up_owner, monkeypatch):
    # Behaviour: the sweep raises the chat's version, so the next poll reads Postgres and sees "expired".
    _, business_id, service_id = make_shop(sign_up_owner)
    chat, _ = chat_request(business_id, service_id, MON_10 + timedelta(days=1))
    before = _version(business_id, chat)
    move_clock(monkeypatch, DUE)

    expiry.expire_business(business_id)

    assert _version(business_id, chat) > before


def test_sweep_twice_changes_nothing_the_second_time(sign_up_owner, monkeypatch):
    # Behaviour: a second run (a retry, two workers, the next hour) changes 0 rows and bumps nothing.
    _, business_id, service_id = make_shop(sign_up_owner)
    chat, _ = chat_request(business_id, service_id, MON_10 + timedelta(days=1))
    move_clock(monkeypatch, DUE)
    assert expiry.expire_business(business_id) == 1
    after_first = _version(business_id, chat)

    assert expiry.expire_business(business_id) == 0
    assert _version(business_id, chat) == after_first


def test_sweep_touches_only_its_own_business(sign_up_owner, monkeypatch):
    # Behaviour: one Business's job never expires another Business's requests (AR-6).
    _, business_a, service_a = make_shop(sign_up_owner)
    _, business_b, service_b = make_shop(sign_up_owner)
    _, request_a = chat_request(business_a, service_a, MON_10 + timedelta(days=1))
    _, request_b = chat_request(business_b, service_b, MON_10 + timedelta(days=1))
    move_clock(monkeypatch, DUE)

    expiry.expire_business(business_a)

    assert (state_of(request_a), state_of(request_b)) == ("expired", "requested")


def test_due_businesses_lists_each_business_once(sign_up_owner, monkeypatch):
    # Behaviour: the cron's one cross-tenant read lists each Business with a due request, once.
    # The test database is shared by all tests, so other tests' rows may show up too.
    _, business_a, service_a = make_shop(sign_up_owner)
    _, business_b, service_b = make_shop(sign_up_owner)
    _, business_c, service_c = make_shop(sign_up_owner)
    chat_request(business_a, service_a, MON_10 + timedelta(days=1))
    chat_request(business_a, service_a, MON_10 + timedelta(days=2))
    chat_request(business_b, service_b, MON_10 + timedelta(days=1))
    move_clock(monkeypatch, NOW + timedelta(hours=6))
    chat_request(business_c, service_c, MON_10 + timedelta(days=1))  # open until NOW + 18 h

    result = expiry.due_businesses(DUE)

    assert {business_a, business_b} <= set(result)
    assert business_c not in result
    assert len(result) == len(set(result))


def test_inbox_badge_requested_expired_or_none(sign_up_owner, monkeypatch):
    # Behaviour: each Inbox row says "requested" (open request), "expired" (its newest Booking
    # expired: swept or not yet), or nothing. A new request after an expired one says "requested".
    owner, business_id, service_id = make_shop(sign_up_owner)
    swept, _ = chat_request(business_id, service_id, MON_10 + timedelta(days=1))
    unswept, _ = chat_request(business_id, service_id, MON_10 + timedelta(days=2))
    asks_again, _ = chat_request(business_id, service_id, MON_10 + timedelta(days=3))
    nothing, _ = ready_chat(business_id, service_id)
    move_clock(monkeypatch, DUE)
    sql("UPDATE bookings SET state = 'expired' WHERE conversation_id = :c", c=swept)  # as the sweep would
    second = quote(business_id, asks_again, service_id).quote_id
    assert accept(business_id, asks_again, second)
    request(business_id, asks_again, second, MON_10 + timedelta(days=4))
    move_clock(monkeypatch, NOW + timedelta(hours=14))
    open_one, _ = chat_request(business_id, service_id, MON_10 + timedelta(days=5))

    rows = page(owner)["conversations"]

    badges = {uuid.UUID(row["conversation_id"]): row["booking_badge"] for row in rows}
    assert badges == {
        swept: "expired",
        unswept: "expired",
        asks_again: "requested",
        nothing: None,
        open_one: "requested",
    }


def test_due_query_needs_system_scope():
    # Behaviour: the cross-tenant read refuses to run outside the audited system scope (AD-3).
    with Session(get_engine()) as session, pytest.raises(SystemScopeRequired):
        businesses_with_due_requests(session, DUE)


def test_sweep_leaves_a_declined_request_alone(sign_up_owner, monkeypatch):
    # Behaviour: the sweep never touches a declined request, even after its expires_at.
    _, business_id, service_id = make_shop(sign_up_owner)
    _, booking_id = chat_request(business_id, service_id, MON_10 + timedelta(days=1))
    decline(business_id, booking_id)  # the row keeps its expires_at
    move_clock(monkeypatch, DUE)

    assert expiry.expire_business(business_id) == 0
    assert state_of(booking_id) == "declined"
