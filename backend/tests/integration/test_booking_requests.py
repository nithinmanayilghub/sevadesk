# Booking Requests (Story 6.6, AR-14, AD-9, AD-15): bookings.create_request, the capacity write
# behind a Slot chip tap. Each call runs in its own Session and transaction inside tenant_scope,
# like the Agent's code action, with inbox's real chat lock as the callback.
#
# The shop (booking_helpers): one Technician, a 60-min Service at ₹499, open Mon-Sat 10:00-18:00
# in India, "now" fixed at Mon 30 Nov 2026 00:00 IST. Every test chat is sent from 127.0.0.1, so
# all chats of one test share one IP hash.
import threading
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import HOUR, MON_10, NOW, book, fixed_clock, make_shop  # noqa: F401
from tests.integration.test_inbox_delete_customer import customer_of, delete
from tests.integration.test_inbox_list import new_chat, set_state
from tests.integration.test_price_quotes import accept, move_clock, quote

from app.core.db import get_engine
from app.core.errors import NotFound
from app.core.tenancy import tenant_scope
from app.modules.bookings import expiry
from app.modules.bookings import service as bookings_service
from app.modules.bookings.models import Booking
from app.modules.bookings.schemas import RequestChoice
from app.modules.bookings.service import SlotUnavailable, TooManyOpenRequests
from app.modules.inbox import service as inbox_service
from app.modules.inbox.service import ChatTaken

pytestmark = pytest.mark.usefixtures("fixed_clock")

ADDRESS = "12 MG Road, Pune"


def sql(statement: str, **params) -> None:
    with get_engine().begin() as connection:
        connection.execute(text(statement), params)


@pytest.fixture
def shop(sign_up_owner):
    """(business_id, service_id) of a ready shop."""
    _, business_id, service_id = make_shop(sign_up_owner)
    return business_id, service_id


def ready_chat(business_id, service_id) -> tuple[uuid.UUID, uuid.UUID]:
    """A chat with an address and an ACCEPTED quote. Returns (conversation_id, quote_id)."""
    chat = new_chat(business_id)
    sql("UPDATE conversations SET address = :a WHERE id = :c", a=ADDRESS, c=chat)
    quote_id = quote(business_id, chat, service_id).quote_id
    assert accept(business_id, chat, quote_id)
    return chat, quote_id


def request_in(session, chat, quote_id, start):
    """create_request with inbox's real callback: lock the chat, check the Agent has it."""
    return bookings_service.create_request(
        session,
        RequestChoice(quote_id=quote_id, starts_at=start),
        lambda: inbox_service.lock_chat_for_request(session, chat),
    )


def request(business_id, chat, quote_id, start=MON_10):
    with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
        return request_in(session, chat, quote_id, start)


def bookings_of(chat) -> list[Booking]:
    with Session(get_engine()) as session:
        return list(session.scalars(select(Booking).where(Booking.conversation_id == chat)))


def state_of(business_id, chat):
    with Session(get_engine()) as session, tenant_scope(business_id):
        booking = bookings_service.chat_booking(session, chat)
        return None if booking is None else booking.state


def free_starts(business_id, service_id) -> set:
    with Session(get_engine()) as session, tenant_scope(business_id):
        return {slot.start for slot in bookings_service.free_slots_for_chat(session, service_id)}


def test_request_saves_requested_booking_with_12h_expiry(shop):
    # Behaviour: a tap saves a requested Booking that holds the Slot for 12 h, with the QUOTE's
    # Price (not the Service's new one), the chat's address, and no Technician yet.
    business_id, service_id = shop
    chat, quote_id = ready_chat(business_id, service_id)
    sql("UPDATE services SET price_paise = 99900 WHERE id = :s", s=service_id)
    out = request(business_id, chat, quote_id)
    assert (out.state, out.starts_at, out.ends_at) == ("requested", MON_10, MON_10 + HOUR)
    [row] = bookings_of(chat)
    assert row.expires_at == NOW + timedelta(hours=12) == NOW + bookings_service.REQUEST_TTL
    assert row.price_paise == 49900
    assert (row.address, row.quote_id, row.technician_membership_id) == (ADDRESS, quote_id, None)
    assert row.visitor_token_id is not None and row.client_ip_hash is not None


def test_refuses_quote_not_accepted(shop):
    business_id, service_id = shop
    chat = new_chat(business_id)
    quote_id = quote(business_id, chat, service_id).quote_id  # shown, never accepted
    with pytest.raises(NotFound):
        request(business_id, chat, quote_id)
    assert bookings_of(chat) == []


def test_refuses_expired_quote(shop, monkeypatch):
    business_id, service_id = shop
    chat, quote_id = ready_chat(business_id, service_id)
    move_clock(monkeypatch, NOW + bookings_service.QUOTE_TTL)
    with pytest.raises(NotFound):
        request(business_id, chat, quote_id, MON_10 + timedelta(days=1))
    assert bookings_of(chat) == []


def test_refuses_other_chats_quote(shop):
    # Behaviour: a quote belongs to ONE chat; another chat can never book with it.
    business_id, service_id = shop
    _, quote_id = ready_chat(business_id, service_id)
    other = new_chat(business_id)
    with pytest.raises(NotFound):
        request(business_id, other, quote_id)
    assert bookings_of(other) == []


def test_repeat_call_returns_same_booking(shop):
    # Behaviour: a double tap finds the first Booking (no recount: its own Slot looks taken).
    business_id, service_id = shop
    chat, quote_id = ready_chat(business_id, service_id)
    first = request(business_id, chat, quote_id)
    assert request(business_id, chat, quote_id).booking_id == first.booking_id
    assert len(bookings_of(chat)) == 1


def test_slot_taken_raises_slot_unavailable(shop):
    business_id, service_id = shop
    chat, quote_id = ready_chat(business_id, service_id)
    book(business_id, service_id, MON_10, "confirmed")  # the only Technician is busy then
    with pytest.raises(SlotUnavailable):
        request(business_id, chat, quote_id)
    assert bookings_of(chat) == []


def test_request_holds_its_slot(shop):
    business_id, service_id = shop
    chat, quote_id = ready_chat(business_id, service_id)
    assert MON_10 in free_starts(business_id, service_id)
    request(business_id, chat, quote_id)
    assert MON_10 not in free_starts(business_id, service_id)


def test_second_open_request_in_chat_refused(shop):
    # Behaviour: one chat holds at most 1 open request, even with a second accepted quote.
    business_id, service_id = shop
    chat, quote_id = ready_chat(business_id, service_id)
    request(business_id, chat, quote_id)
    sql("UPDATE price_quotes SET expires_at = :t WHERE id = :q", t=NOW, q=quote_id)  # make room for a new quote
    second = quote(business_id, chat, service_id).quote_id
    assert accept(business_id, chat, second)
    with pytest.raises(TooManyOpenRequests) as refused:
        request(business_id, chat, second, MON_10 + 2 * HOUR)
    assert refused.value.limit == "chat"
    assert bookings_service.MAX_OPEN_REQUESTS_PER_CHAT == 1


def test_visitor_limit(shop):
    # Behaviour: one browser (visitor token) holds at most 2 open requests across its chats.
    business_id, service_id = shop
    chats = [ready_chat(business_id, service_id) for _ in range(3)]
    sql(
        "UPDATE conversations SET visitor_token_id = (SELECT visitor_token_id FROM conversations WHERE id = :first)"
        " WHERE id = ANY(:ids)",
        first=chats[0][0],
        ids=[chat for chat, _ in chats],
    )
    request(business_id, *chats[0], MON_10)
    request(business_id, *chats[1], MON_10 + 2 * HOUR)
    with pytest.raises(TooManyOpenRequests) as refused:
        request(business_id, *chats[2], MON_10 + 4 * HOUR)
    assert refused.value.limit == "visitor"
    assert bookings_service.MAX_OPEN_REQUESTS_PER_VISITOR == 2


def test_ip_limit(shop, monkeypatch):
    # Behaviour: one IP holds at most MAX_OPEN_REQUESTS_PER_IP open requests (10; 2 here, so the
    # test stays short). All test chats come from one IP, each from its own browser.
    business_id, service_id = shop
    monkeypatch.setattr(bookings_service, "MAX_OPEN_REQUESTS_PER_IP", 2)
    chats = [ready_chat(business_id, service_id) for _ in range(3)]
    request(business_id, *chats[0], MON_10)
    request(business_id, *chats[1], MON_10 + 2 * HOUR)
    with pytest.raises(TooManyOpenRequests) as refused:
        request(business_id, *chats[2], MON_10 + 4 * HOUR)
    assert refused.value.limit == "ip"


def test_ip_limit_constant():
    assert bookings_service.MAX_OPEN_REQUESTS_PER_IP == 10


def test_expired_request_does_not_count(shop, monkeypatch):
    # Behaviour: a request past its 12 h is no longer open: the chat may ask again.
    business_id, service_id = shop
    chat, quote_id = ready_chat(business_id, service_id)
    request(business_id, chat, quote_id, MON_10 + timedelta(days=1))
    move_clock(monkeypatch, NOW + timedelta(hours=13))
    second = quote(business_id, chat, service_id).quote_id
    assert accept(business_id, chat, second)
    assert request(business_id, chat, second, MON_10 + timedelta(days=2)).state == "requested"
    # Story 6.9: the sweep then writes the OLD one down as expired and leaves the new one open.
    assert expiry.expire_business(business_id) == 1
    assert state_of(business_id, chat) == "requested"


def test_chat_taken_books_nothing(shop):
    # Behaviour: a person took the chat -> the callback raises ChatTaken and nothing is saved.
    business_id, service_id = shop
    chat, quote_id = ready_chat(business_id, service_id)
    set_state(chat, "handoff")
    with pytest.raises(ChatTaken):
        request(business_id, chat, quote_id)
    assert bookings_of(chat) == []


def test_two_requests_for_last_slot_one_wins(shop):
    # Behaviour: two chats tap the same last Slot at once. The capacity lock makes the second
    # WAIT; its recount then sees the first request: SlotUnavailable. One Booking, never two.
    business_id, service_id = shop
    first_chat, first_quote = ready_chat(business_id, service_id)
    second_chat, second_quote = ready_chat(business_id, service_id)
    result: dict = {}

    def second() -> None:
        try:
            result["booking"] = request(business_id, second_chat, second_quote)
        except BaseException as error:  # noqa: BLE001 - checked below
            result["error"] = error

    with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
        request_in(session, first_chat, first_quote, MON_10)  # holds the lock, not committed
        thread = threading.Thread(target=second)
        thread.start()
        thread.join(timeout=1.0)
        assert thread.is_alive()  # waiting for the capacity lock
    thread.join(timeout=10)
    assert isinstance(result.get("error"), SlotUnavailable)
    assert len(bookings_of(first_chat)) == 1 and bookings_of(second_chat) == []


def test_chat_booking_has_the_effective_state(shop, monkeypatch):
    # Behaviour: the chat's newest Booking, with its effective state (expired is worked out on read).
    business_id, service_id = shop
    chat, quote_id = ready_chat(business_id, service_id)
    assert state_of(business_id, chat) is None
    request(business_id, chat, quote_id)
    assert state_of(business_id, chat) == "requested"
    move_clock(monkeypatch, NOW + timedelta(hours=12))
    assert state_of(business_id, chat) == "expired"


def test_customer_delete_with_request(shop):
    # Behaviour: a Customer delete still works with a request on the chat: Booking, quote and
    # chat all go (bookings first, then the chat; the quote goes with the chat).
    business_id, service_id = shop
    chat, quote_id = ready_chat(business_id, service_id)
    request(business_id, chat, quote_id)
    delete(business_id, customer_of(chat))
    assert bookings_of(chat) == []


def test_used_quote_is_not_open_after_its_request(shop, monkeypatch):
    # Regression (final review): a quote that made a Booking is used up. After the request expires
    # (12 h) the quote is still unexpired (24 h), but the chat must NOT reuse it: that tap would
    # return the old expired Booking (UNIQUE quote_id) and book nothing. A new Price comes instead.
    business_id, service_id = shop
    chat, quote_id = ready_chat(business_id, service_id)
    request(business_id, chat, quote_id, MON_10 + timedelta(days=1))
    move_clock(monkeypatch, NOW + timedelta(hours=13))
    with Session(get_engine()) as session, tenant_scope(business_id):
        assert bookings_service.current_quote(session, chat, service_id) is None
    assert quote(business_id, chat, service_id).quote_id != quote_id
