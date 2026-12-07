# Price quotes (Story 6.5, AR-13): code makes a quote from the Service Price; only a chip tap
# accepts it. Each call runs in its own Session and transaction inside tenant_scope, like one
# step of the Agent's job.
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import NOW, fixed_clock, make_shop  # noqa: F401 (fixture)
from tests.integration.test_inbox_delete_customer import customer_of, delete
from tests.integration.test_inbox_list import new_chat
from tests.integration.test_tenant_isolation import SERVICE

from app.core.db import get_engine
from app.core.errors import NotFound
from app.core.tenancy import tenant_scope
from app.modules.bookings import service as bookings_service
from app.modules.bookings.models import PriceQuote
from app.modules.business import service as business_service

pytestmark = pytest.mark.usefixtures("fixed_clock")


def run(business_id: uuid.UUID, fn, *args):
    """Call one bookings function in its own transaction, as this Business."""
    with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
        return fn(session, *args)


def quote(business_id, conversation_id, service_id):
    return run(business_id, bookings_service.quote_price, conversation_id, service_id)


def current(business_id, conversation_id, service_id):
    return run(business_id, bookings_service.current_quote, conversation_id, service_id)


def accept(business_id, conversation_id, quote_id) -> bool:
    return run(business_id, bookings_service.accept_quote, conversation_id, quote_id)


def quote_rows(conversation_id: uuid.UUID) -> int:
    """How many quotes this chat has (a direct read, no tenant rules)."""
    with Session(get_engine()) as session:
        query = select(func.count()).select_from(PriceQuote).where(PriceQuote.conversation_id == conversation_id)
        return session.scalar(query)


def move_clock(monkeypatch, to) -> None:
    monkeypatch.setattr(business_service, "_now", lambda: to)


@pytest.fixture
def shop_chat(sign_up_owner):
    """(owner client, business_id, service_id, conversation_id): a shop with one chat."""
    owner, business_id, service_id = make_shop(sign_up_owner)
    return owner, business_id, service_id, new_chat(business_id)


def test_quote_stores_service_price_and_expiry(shop_chat):
    # Behaviour: the quote copies the Service Price and lasts QUOTE_TTL (24 h).
    _, business_id, service_id, chat = shop_chat
    q = quote(business_id, chat, service_id)
    assert q.price_paise == SERVICE["price_paise"]
    assert q.expires_at == NOW + bookings_service.QUOTE_TTL
    assert bookings_service.QUOTE_TTL == timedelta(hours=24)
    assert (q.service_id, q.accepted) == (service_id, False)


def test_second_quote_reuses_open_quote(shop_chat):
    # Behaviour: asking again gives the same open quote, not a second row.
    _, business_id, service_id, chat = shop_chat
    first = quote(business_id, chat, service_id)
    assert quote(business_id, chat, service_id).quote_id == first.quote_id
    assert quote_rows(chat) == 1


def test_expired_quote_is_not_reused(shop_chat, monkeypatch):
    # Behaviour: after expiry a new quote is made, and it is the current one.
    _, business_id, service_id, chat = shop_chat
    old = quote(business_id, chat, service_id)
    move_clock(monkeypatch, old.expires_at)  # expires_at itself is already "expired" (> now fails)
    assert current(business_id, chat, service_id) is None
    new = quote(business_id, chat, service_id)
    assert new.quote_id != old.quote_id
    assert current(business_id, chat, service_id).quote_id == new.quote_id


def test_current_quote_is_per_service(shop_chat):
    # Behaviour: an accepted quote for Service A says nothing about Service B.
    owner, business_id, service_a, chat = shop_chat
    response = owner.post("/api/v1/services", json={**SERVICE, "name": "AC repair"})
    service_b = uuid.UUID(response.json()["service_id"])
    assert accept(business_id, chat, quote(business_id, chat, service_a).quote_id) is True
    assert current(business_id, chat, service_b) is None
    assert current(business_id, chat, service_a).accepted is True


def test_price_change_after_quote_keeps_quoted_price(shop_chat):
    # Behaviour: the Owner's later Price change does not change a quote already given.
    owner, business_id, service_id, chat = shop_chat
    quote(business_id, chat, service_id)
    assert owner.put(f"/api/v1/services/{service_id}", json={**SERVICE, "price_paise": 99900}).status_code == 200
    assert current(business_id, chat, service_id).price_paise == SERVICE["price_paise"]


def test_accept_marks_quote_accepted_once(shop_chat):
    # Behaviour: accept says yes, a second accept (a double tap) also says yes, and it is stored.
    _, business_id, service_id, chat = shop_chat
    q = quote(business_id, chat, service_id)
    assert accept(business_id, chat, q.quote_id) is True
    assert accept(business_id, chat, q.quote_id) is True
    assert current(business_id, chat, service_id).accepted is True


def test_accept_refuses_expired_quote(shop_chat, monkeypatch):
    # Behaviour: a tap after expiry accepts nothing.
    _, business_id, service_id, chat = shop_chat
    q = quote(business_id, chat, service_id)
    move_clock(monkeypatch, q.expires_at + timedelta(minutes=1))
    assert accept(business_id, chat, q.quote_id) is False


def test_accept_refuses_other_conversations_quote(shop_chat):
    # Behaviour: chat 2 cannot accept chat 1's quote.
    _, business_id, service_id, chat = shop_chat
    other_chat = new_chat(business_id, "someone else")
    q = quote(business_id, chat, service_id)
    assert accept(business_id, other_chat, q.quote_id) is False
    assert current(business_id, chat, service_id).accepted is False


def test_quote_is_invisible_to_other_business(shop_chat, sign_up_owner):
    # Behaviour: Business B can neither see nor accept Business A's quote (AD-3).
    _, business_a, service_id, chat = shop_chat
    _, business_b, _ = make_shop(sign_up_owner)
    q = quote(business_a, chat, service_id)
    assert current(business_b, chat, service_id) is None
    assert accept(business_b, chat, q.quote_id) is False
    assert current(business_a, chat, service_id).accepted is False


def test_inactive_service_cannot_be_quoted(shop_chat):
    # Behaviour: a deactivated Service gets no quote.
    owner, business_id, service_id, chat = shop_chat
    assert owner.put(f"/api/v1/services/{service_id}", json={**SERVICE, "is_active": False}).status_code == 200
    with pytest.raises(NotFound):
        quote(business_id, chat, service_id)


def test_customer_delete_removes_quotes(shop_chat):
    # Behaviour: deleting the Customer still works, and their chat's quote goes with the chat.
    _, business_id, service_id, chat = shop_chat
    quote(business_id, chat, service_id)
    delete(business_id, customer_of(chat))
    assert quote_rows(chat) == 0
