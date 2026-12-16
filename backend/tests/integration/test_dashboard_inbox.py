# The inbox reads the Dashboard needs (story 8.1, FR-28). inbox owns Customers and chats, so it
# adds the Customer facts to bookings' request cards, exactly as it does for the chat's own card.
# The fixed clock: "now" is Mon 30 Nov 2026 00:00 in India (booking_helpers.py).
import uuid
from datetime import datetime

import pytest
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import HOUR, NOW, fixed_clock, owner_actor
from tests.integration.test_booking_requests import ready_chat, request, shop, sql
from tests.integration.test_inbox_list import new_chat, set_last_message_at, set_state

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.inbox import service as inbox_service

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock", "shop"]  # imported so pytest can find the fixtures by name


def _cards(business_id: uuid.UUID):
    with Session(get_engine()) as session, tenant_scope(business_id):
        return inbox_service.waiting_request_cards(session, owner_actor(business_id))


def _handoffs(business_id: uuid.UUID):
    with Session(get_engine()) as session, tenant_scope(business_id):
        return inbox_service.handoff_rows(session, owner_actor(business_id))


def _new_chats(business_id: uuid.UUID, start: datetime, end: datetime) -> int:
    with Session(get_engine()) as session, tenant_scope(business_id):
        return inbox_service.count_new_conversations(session, owner_actor(business_id), start, end)


def test_request_card_has_customer_facts(shop):
    business_id, service_id = shop
    chat, quote_id = ready_chat(business_id, service_id)
    sql("UPDATE conversations SET name = 'Anil', problem = 'Not cooling' WHERE id = :c", c=chat)
    sql(
        "UPDATE customers SET phone = '+919876543210' WHERE id = (SELECT customer_id FROM conversations WHERE id = :c)",
        c=chat,
    )
    booking = request(business_id, chat, quote_id)

    (card,) = _cards(business_id)

    assert card.booking_id == booking.booking_id
    assert card.conversation_id == chat
    assert card.customer_name == "Anil"
    assert card.customer_phone == "+919876543210"
    assert card.problem == "Not cooling"


def test_request_card_without_name_or_phone(shop):
    business_id, service_id = shop
    chat, quote_id = ready_chat(business_id, service_id)
    request(business_id, chat, quote_id)

    (card,) = _cards(business_id)

    assert card.customer_name is None
    assert card.customer_phone is None


def test_handoff_rows_only_handoff_newest_first(shop):
    business_id, _ = shop
    agent_chat, older, newer = new_chat(business_id), new_chat(business_id), new_chat(business_id)
    set_state(older, "handoff")
    set_state(newer, "handoff")
    set_last_message_at(older, NOW - 2 * HOUR)
    set_last_message_at(newer, NOW - HOUR)

    rows = _handoffs(business_id)

    assert [row.conversation_id for row in rows] == [newer, older]
    assert agent_chat not in [row.conversation_id for row in rows]
    assert rows[0].state == "handoff"
    assert rows[0].last_message_preview == "Fan not working"


def test_new_conversations_counted_in_window(shop):
    business_id, _ = shop
    inside, before, after = new_chat(business_id), new_chat(business_id), new_chat(business_id)
    # created_at comes from the database's REAL clock, not the fixed one: set it by hand.
    for chat, at in [(inside, NOW + HOUR), (before, NOW - HOUR), (after, NOW + 7 * 24 * HOUR)]:
        sql("UPDATE conversations SET created_at = :t WHERE id = :c", t=at, c=chat)

    assert _new_chats(business_id, NOW, NOW + 7 * 24 * HOUR) == 1
