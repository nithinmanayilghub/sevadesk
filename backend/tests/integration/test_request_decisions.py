# Staff act on a Booking Request (Story 6.8, FR-25, AR-14, AD-9): bookings.confirm_request,
# change_request and decline_request. Each runs in its own Session and transaction inside
# tenant_scope, like a route does.
#
# The shop (booking_helpers): one Owner who is also the one Technician, a 60-min "Fan repair" at
# ₹499, open Mon-Sat 10:00-18:00 in India, "now" fixed at Mon 30 Nov 2026 00:00 IST.
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import (  # noqa: F401
    HOUR,
    MON_10,
    NOW,
    book,
    fixed_clock,
    make_shop,
    member_actor,
    owner_actor,
)
from tests.integration.conftest import membership_of, set_owner_roles
from tests.integration.test_booking_requests import ADDRESS, ready_chat, request, sql
from tests.integration.test_price_quotes import move_clock

from app.core.db import get_engine
from app.core.errors import AppError, Forbidden, NotFound
from app.core.tenancy import tenant_scope
from app.modules.accounts import service as accounts_service
from app.modules.bookings import service as bookings_service
from app.modules.bookings.models import Booking
from app.modules.bookings.schemas import RequestChange
from app.modules.bookings.service import BookingStateChanged, ServiceTurnedOff, SlotUnavailable, TechnicianBusy
from app.modules.bookings.status import status_of

pytestmark = pytest.mark.usefixtures("fixed_clock")


def run(business_id, action, *args, actor=None):
    """One bookings action in its own transaction, as the Owner unless an actor is given."""
    with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
        return action(session, actor or owner_actor(business_id), *args)


def confirm(business_id, booking_id, technician_id=None, actor=None):
    return run(business_id, bookings_service.confirm_request, booking_id, technician_id, actor=actor)


def row_of(booking_id) -> Booking:
    with Session(get_engine()) as session:
        return session.scalars(select(Booking).where(Booking.id == booking_id)).one()


def open_request(business_id, service_id, start=MON_10) -> uuid.UUID:
    """A live Booking Request from a ready chat. Returns the Booking id."""
    chat, quote_id = ready_chat(business_id, service_id)
    return request(business_id, chat, quote_id, start).booking_id


@pytest.fixture
def shop(sign_up_owner):
    """(business_id, service_id) of a ready shop with one Technician."""
    _, business_id, service_id = make_shop(sign_up_owner)
    return business_id, service_id


@pytest.fixture
def two_technicians(sign_up_owner, invite_member):
    """(business_id, service_id, second Technician's membership id): a shop with 2 Technicians."""
    owner, business_id, service_id = make_shop(sign_up_owner)
    second = invite_member(owner, ["technician"])
    return business_id, service_id, second.membership_id


def test_confirm_with_one_technician_assigns_them(shop):
    # Behaviour: with one active Technician, Confirm needs no pick: that one gets the job.
    business_id, service_id = shop
    booking_id = open_request(business_id, service_id)
    out = confirm(business_id, booking_id)
    assert (out.state, out.technician_membership_id) == ("confirmed", membership_of(business_id))
    assert row_of(booking_id).state == "confirmed"


def test_confirm_needs_a_pick_with_two_technicians(two_technicians):
    # Behaviour: with 2+ Technicians the system never guesses who goes: a 422 on the picker.
    business_id, service_id, _ = two_technicians
    booking_id = open_request(business_id, service_id)
    with pytest.raises(AppError) as error:
        confirm(business_id, booking_id)
    assert error.value.status_code == 422
    assert [field.field for field in error.value.fields] == ["technician_membership_id"]
    assert row_of(booking_id).state == "requested"


def test_confirm_refuses_a_busy_technician(two_technicians):
    # Behaviour: the picked Technician already has a confirmed job then: TechnicianBusy (AR-14).
    business_id, service_id, second = two_technicians
    book(business_id, service_id, MON_10, "confirmed", technician_id=second)
    booking_id = open_request(business_id, service_id)  # room left: 2 Technicians, 1 job
    with pytest.raises(TechnicianBusy):
        confirm(business_id, booking_id, second)
    assert row_of(booking_id).state == "requested"


def test_confirm_with_no_active_technician(shop):
    # Behaviour: the team has nobody active now: a clear 422, not "Pick a Technician" with no list.
    business_id, service_id = shop
    booking_id = open_request(business_id, service_id)
    set_owner_roles(business_id, ["owner"])  # the only Technician is a Technician no more
    with pytest.raises(AppError) as error:
        confirm(business_id, booking_id)
    assert error.value.status_code == 422
    assert error.value.fields[0].message == "No active Technician. Add one in Team settings first."


def test_expired_request_cannot_be_confirmed_or_declined(shop, monkeypatch):
    # Behaviour: past expires_at (not swept yet) a request is expired: nothing may move it.
    business_id, service_id = shop
    booking_id = open_request(business_id, service_id, MON_10 + timedelta(days=1))
    move_clock(monkeypatch, NOW + timedelta(hours=12))
    with pytest.raises(BookingStateChanged) as error:
        confirm(business_id, booking_id)
    assert "expired" in error.value.message
    assert row_of(booking_id).state == "requested"


def test_confirm_twice_is_refused(shop):
    # Behaviour: a second Confirm finds a confirmed job: 409 that names the state now.
    business_id, service_id = shop
    booking_id = open_request(business_id, service_id)
    confirm(business_id, booking_id)
    with pytest.raises(BookingStateChanged) as error:
        confirm(business_id, booking_id)
    assert "confirmed" in error.value.message


def test_technician_only_user_cannot_confirm(two_technicians):
    # Behaviour: a Technician-only User gets 403 and learns nothing.
    business_id, service_id, second = two_technicians
    booking_id = open_request(business_id, service_id)
    with pytest.raises(Forbidden):
        confirm(business_id, booking_id, actor=member_actor(second))
    assert row_of(booking_id).state == "requested"


def test_other_business_request_is_not_found(shop, sign_up_owner):
    # Behaviour: another Business's request is a 404 (tenant filter), never a 403 or a change.
    business_id, service_id = shop
    booking_id = open_request(business_id, service_id)
    _, other_business_id, _ = make_shop(sign_up_owner)
    with pytest.raises(NotFound):
        confirm(other_business_id, booking_id)
    assert row_of(booking_id).state == "requested"


def test_live_request_offers_confirm_change_decline(shop):
    # Behaviour: Owner and Staff see the three moves on a live request.
    business_id, service_id = shop
    row = row_of(open_request(business_id, service_id))
    permissions = accounts_service.permissions_for({"owner"})
    assert status_of(row, NOW, permissions).actions == ("confirm", "change", "decline")


def change(business_id, booking_id, starts_at, technician_id=None):
    choice = RequestChange(starts_at=starts_at, technician_membership_id=technician_id)
    return run(business_id, bookings_service.change_request, booking_id, choice)


def decline(business_id, booking_id):
    return run(business_id, bookings_service.decline_request, booking_id)


def free_starts(business_id, service_id) -> set:
    with Session(get_engine()) as session, tenant_scope(business_id):
        return {slot.start for slot in bookings_service.free_slots_for_chat(session, service_id)}


def test_change_moves_to_a_free_slot_and_confirms(shop):
    # Behaviour: Change = a new free Slot, then confirmed; the old Slot is free; the Price stays.
    business_id, service_id = shop
    booking_id = open_request(business_id, service_id)
    out = change(business_id, booking_id, MON_10 + 2 * HOUR)
    assert (out.state, out.starts_at, out.ends_at) == ("confirmed", MON_10 + 2 * HOUR, MON_10 + 3 * HOUR)
    assert out.technician_membership_id == membership_of(business_id)
    assert out.price_paise == 49900
    assert MON_10 in free_starts(business_id, service_id)


def test_change_to_a_taken_slot_is_refused(shop):
    # Behaviour: the recount refuses a time that is not free: nothing changes.
    business_id, service_id = shop
    book(business_id, service_id, MON_10 + 2 * HOUR, "confirmed")
    booking_id = open_request(business_id, service_id)
    with pytest.raises(SlotUnavailable):
        change(business_id, booking_id, MON_10 + 2 * HOUR)
    row = row_of(booking_id)
    assert (row.state, row.starts_at) == ("requested", MON_10)


def test_change_with_service_turned_off(shop):
    # Behaviour: the Service was turned off after the request: Change says so (409); Confirm works.
    business_id, service_id = shop
    booking_id = open_request(business_id, service_id)
    sql("UPDATE services SET is_active = false WHERE id = :s", s=service_id)
    with pytest.raises(ServiceTurnedOff):
        change(business_id, booking_id, MON_10 + 2 * HOUR)
    assert confirm(business_id, booking_id).state == "confirmed"


def test_decline_frees_the_slot(shop):
    # Behaviour: Decline -> declined, no Technician, and the Slot is free for others.
    business_id, service_id = shop
    booking_id = open_request(business_id, service_id)
    assert MON_10 not in free_starts(business_id, service_id)
    out = decline(business_id, booking_id)
    assert (out.state, out.technician_membership_id) == ("declined", None)
    assert MON_10 in free_starts(business_id, service_id)


def test_expired_request_cannot_be_changed_or_declined(shop, monkeypatch):
    # Behaviour: like Confirm, Change and Decline refuse an expired (not swept) request.
    business_id, service_id = shop
    booking_id = open_request(business_id, service_id, MON_10 + timedelta(days=1))
    move_clock(monkeypatch, NOW + timedelta(hours=12))
    with pytest.raises(BookingStateChanged):
        decline(business_id, booking_id)
    with pytest.raises(BookingStateChanged):
        change(business_id, booking_id, MON_10 + timedelta(days=1, hours=2))
    assert row_of(booking_id).state == "requested"


# ---------------------------------------------------------------- reads for the card and the badge


def card(business_id, chat):
    return run(business_id, bookings_service.open_request_for_chat, chat)


def badges(business_id, chats) -> dict:
    with Session(get_engine()) as session, tenant_scope(business_id):
        return bookings_service.chat_request_badges(session, set(chats))


def test_card_shows_the_open_request(shop):
    # Behaviour: the card gets every fact Staff need to decide, plus what they may do.
    business_id, service_id = shop
    chat, quote_id = ready_chat(business_id, service_id)
    booking_id = request(business_id, chat, quote_id).booking_id
    out = card(business_id, chat)
    assert out.booking_id == booking_id
    assert (out.service_name, out.price_paise, out.address) == ("Fan repair", 49900, ADDRESS)
    assert (out.starts_at, out.ends_at) == (MON_10, MON_10 + HOUR)
    assert out.expires_at == NOW + timedelta(hours=12)
    assert out.timezone == "Asia/Kolkata"
    assert out.actions == ["confirm", "change", "decline"]
    assert [t.membership_id for t in out.technicians] == [membership_of(business_id)]


def test_card_is_none_without_open_request(shop, monkeypatch):
    # Behaviour: no request, a declined one, or an expired one -> no card.
    business_id, service_id = shop
    chat, quote_id = ready_chat(business_id, service_id)
    assert card(business_id, chat) is None
    booking_id = request(business_id, chat, quote_id).booking_id
    decline(business_id, booking_id)
    assert card(business_id, chat) is None
    other_chat, other_quote = ready_chat(business_id, service_id)
    request(business_id, other_chat, other_quote, MON_10 + timedelta(days=1))
    move_clock(monkeypatch, NOW + timedelta(hours=12))
    assert card(business_id, other_chat) is None


def test_card_survives_a_later_manual_booking(shop):
    # Behaviour: a job booked by hand on the same chat later does not hide the open request.
    business_id, service_id = shop
    chat, quote_id = ready_chat(business_id, service_id)
    booking_id = request(business_id, chat, quote_id).booking_id
    later = book(business_id, service_id, MON_10 + 3 * HOUR, "confirmed")
    sql("UPDATE bookings SET conversation_id = :c WHERE id = :b", c=chat, b=later)
    assert card(business_id, chat).booking_id == booking_id


def test_badges(shop, monkeypatch):
    # Behaviour: a chat with a LIVE request gets "requested" (same rule as the card); once it
    # passes its 12 h, "expired" (Story 6.9), even before the sweep writes it; others get none.
    business_id, service_id = shop
    with_request, quote_id = ready_chat(business_id, service_id)
    request(business_id, with_request, quote_id, MON_10 + timedelta(days=1))
    without, _ = ready_chat(business_id, service_id)
    assert badges(business_id, [with_request, without]) == {with_request: "requested"}
    assert badges(business_id, []) == {}
    move_clock(monkeypatch, NOW + timedelta(hours=12))
    assert badges(business_id, [with_request, without]) == {with_request: "expired"}
