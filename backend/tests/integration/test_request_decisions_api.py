# Staff act on a Booking Request through the API (Story 6.8, FR-25, UX-DR21, AD-15):
# GET  /inbox/conversations/{id}/booking-request   (the card)
# POST /inbox/booking-requests/{id}/confirm | change | decline
# The Customer learns the decision as ONE system Message, on the Chat Page poll.
#
# The shop (booking_helpers): "Test Shop", one Owner who is also the one Technician, a 60-min
# "Fan repair" at ₹499, open Mon-Sat 10:00-18:00 in India, "now" fixed at Mon 30 Nov 2026 00:00 IST.
import threading
import time
import uuid
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import MON_10, fixed_clock, make_shop, owner_actor  # noqa: F401
from tests.integration.test_booking_requests import ADDRESS
from tests.integration.test_chat_messages import post
from tests.integration.test_chat_poll import poll
from tests.integration.test_price_quotes import accept, quote
from tests.integration.test_tenant_isolation import _setup

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.bookings import service as bookings_service
from app.modules.bookings.models import Booking
from app.modules.bookings.schemas import RequestChoice
from app.modules.bookings.service import BookingStateChanged
from app.modules.inbox import agent_chat
from app.modules.inbox import poll as poll_module
from app.modules.inbox import service as inbox_service
from app.modules.inbox.models import Conversation, Message
from app.modules.inbox.schemas import RequestDeclineIn

pytestmark = pytest.mark.usefixtures("fixed_clock")


@dataclass
class Asked:
    """A shop whose one Customer has an open Booking Request at MON_10."""

    owner: TestClient
    customer: TestClient  # the Customer's browser: polls the Chat Page
    slug: str
    business_id: uuid.UUID
    chat: uuid.UUID
    booking_id: uuid.UUID
    cursor: str  # the Customer's poll cursor from BEFORE the decision


@pytest.fixture
def asked(make_client, sign_up_owner) -> Asked:
    owner, business_id, service_id = make_shop(sign_up_owner)
    slug = _setup(owner)["chat_slug"]
    customer = make_client()
    post(customer, slug, "Fan not working")
    with Session(get_engine()) as session:
        chat = session.scalars(select(Conversation.id).where(Conversation.business_id == business_id)).one()
    with Session(get_engine()) as session, session.begin():
        session.execute(update(Conversation).where(Conversation.id == chat).values(address=ADDRESS))
    quote_id = quote(business_id, chat, service_id).quote_id
    assert accept(business_id, chat, quote_id)
    with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
        booking = bookings_service.create_request(
            session,
            RequestChoice(quote_id=quote_id, starts_at=MON_10),
            lambda: agent_chat.lock_chat_for_request(session, chat),
        )
    cursor = poll(customer, slug)["cursor"]
    return Asked(owner, customer, slug, business_id, chat, booking.booking_id, cursor)


def act(asked: Asked, action: str, body: dict | None = None):
    return asked.owner.post(f"/api/v1/inbox/booking-requests/{asked.booking_id}/{action}", json=body or {})


def system_bodies(chat: uuid.UUID) -> list[str]:
    with Session(get_engine()) as session:
        query = select(Message.body).where(Message.conversation_id == chat, Message.author_type == "system")
        return list(session.scalars(query.order_by(Message.seq)))


def state_of(booking_id: uuid.UUID) -> str:
    with Session(get_engine()) as session:
        return session.scalars(select(Booking.state).where(Booking.id == booking_id)).one()


def test_confirm_tells_the_customer(asked):
    # Behaviour: Confirm -> confirmed, and the Customer's next poll shows the Confirmed line.
    response = act(asked, "confirm", {"technician_membership_id": None})
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "confirmed"
    after = poll(asked.customer, asked.slug, asked.cursor)
    assert after["changed"] is True
    last = after["messages"][-1]
    assert (last["author_type"], last["body"]) == ("system", "Confirmed: Fan repair, Mon, 30 Nov, 10:00 am.")
    assert after["snapshot"]["booking"]["state"] == "confirmed"
    assert after["snapshot"]["conversation_state"] == "agent"  # a decision does not take the chat


def test_change_tells_the_new_time(asked):
    # Behaviour: Change -> the Confirmed line names the NEW time.
    response = act(asked, "change", {"starts_at": "2026-11-30T12:00:00+05:30"})
    assert response.status_code == 200, response.text
    assert system_bodies(asked.chat) == ["Confirmed: Fan repair, Mon, 30 Nov, 12:00 pm."]


def test_decline_tells_the_reason(asked):
    # Behaviour: Decline -> declined; the line names the Business and the reason (one period).
    response = act(asked, "decline", {"reason": "  No technician free.  "})
    assert response.status_code == 200, response.text
    assert state_of(asked.booking_id) == "declined"
    assert system_bodies(asked.chat) == ["Test Shop can't take this request. Reason: No technician free."]


@pytest.mark.parametrize("reason", ["   ", "x" * 201, "a\x00b"])
def test_decline_reason_rules(asked, reason):
    # Behaviour: an empty, too long, or odd-character reason is a 422 on `reason`; nothing changes.
    response = act(asked, "decline", {"reason": reason})
    assert response.status_code == 422, response.text
    assert [field["field"] for field in response.json()["error"]["fields"]] == ["reason"]
    assert state_of(asked.booking_id) == "requested"
    assert system_bodies(asked.chat) == []


def test_two_users_act_at_once_one_wins(asked):
    # Behaviour: Confirm holds the lock; a Decline at the same moment WAITS, then loses with a
    # clear 409. Exactly one system Message.
    result: dict = {}

    def second() -> None:
        try:
            with Session(get_engine()) as session, session.begin(), tenant_scope(asked.business_id):
                inbox_service.decline_request(
                    session, owner_actor(asked.business_id), asked.booking_id, RequestDeclineIn(reason="Busy")
                )
        except BaseException as error:  # noqa: BLE001 - checked below
            result["error"] = error

    actor = owner_actor(asked.business_id)
    with Session(get_engine()) as session, session.begin(), tenant_scope(asked.business_id):
        inbox_service.confirm_request(session, actor, asked.booking_id, None)  # holds the lock
        thread = threading.Thread(target=second)
        thread.start()
        thread.join(timeout=1.0)
        assert thread.is_alive()  # waiting for the capacity lock
    thread.join(timeout=10)
    assert isinstance(result.get("error"), BookingStateChanged)
    assert "confirmed" in result["error"].message
    assert state_of(asked.booking_id) == "confirmed"
    assert len(system_bodies(asked.chat)) == 1


def test_decision_ends_a_pending_reply(asked):
    # Behaviour (accepted limit): the decision line is a Business-side Message, so a Customer
    # Message typed before it is no longer "owed" an Agent reply.
    post(asked.customer, asked.slug, "Is it confirmed?")
    assert poll(asked.customer, asked.slug)["snapshot"]["reply_pending"] is True
    assert act(asked, "confirm").status_code == 200
    with Session(get_engine()) as session, tenant_scope(asked.business_id):
        answer = poll_module.poll_for_member(session, owner_actor(asked.business_id), asked.chat, None)
    assert answer.snapshot.reply_pending is False


def test_card_route(asked, invite_member, sign_up_owner):
    # Behaviour: the card for Owner/Staff; null once decided; 403 for a Technician; 404 elsewhere.
    url = f"/api/v1/inbox/conversations/{asked.chat}/booking-request"
    body = asked.owner.get(url).json()
    assert body["booking_id"] == str(asked.booking_id)
    assert (body["customer_name"], body["customer_phone"], body["problem"]) == (None, None, None)
    assert body["address"] == ADDRESS
    with Session(get_engine()) as session, session.begin():
        session.execute(update(Conversation).where(Conversation.id == asked.chat).values(name="Ravi"))
    assert asked.owner.get(url).json()["customer_name"] == "Ravi"

    technician = invite_member(asked.owner, ["technician"])
    assert technician.client.get(url).status_code == 403
    other_owner, _ = sign_up_owner()
    assert other_owner.get(url).status_code == 404

    assert act(asked, "decline", {"reason": "Busy"}).status_code == 200
    response = asked.owner.get(url)
    assert (response.status_code, response.json()) == (200, None)


def test_inbox_row_badge(asked, make_client):
    # Behaviour: the Inbox row of a chat with an open request says so; other rows do not.
    post(make_client(), asked.slug, "Another visitor")
    rows = asked.owner.get("/api/v1/inbox/conversations").json()["conversations"]
    badges = {row["conversation_id"]: row["booking_badge"] for row in rows}
    assert badges.pop(str(asked.chat)) == "requested"
    assert list(badges.values()) == [None]


def test_decision_lines_hide_the_time_from_the_ai(asked):
    # Behaviour: after a Confirm, the Customer asks "when?"; the AI's history holds no time, and
    # the Agent answers (no guardrail Handoff from a time it repeated).
    from app.modules.agent import reply
    from app.modules.agent.adapters.fake import FakeAI

    class RecordingAI(FakeAI):
        def __init__(self):
            super().__init__()
            self.texts: list[str] = []

        def reply(self, system, turns, *args, **kwargs):
            self.texts += [turn.text for turn in turns]
            return super().reply(system, turns, *args, **kwargs)

    assert act(asked, "confirm").status_code == 200
    post(asked.customer, asked.slug, "When is it?")
    with Session(get_engine()) as session:
        seq = session.scalars(select(Conversation.last_seq).where(Conversation.id == asked.chat)).one()
    ai = RecordingAI()
    reply.answer(asked.business_id, asked.chat, seq, ai, time.time())
    assert ai.texts, "the AI was called"
    assert not any("10:00" in text for text in ai.texts)
    with Session(get_engine()) as session:
        state = session.scalars(select(Conversation.state).where(Conversation.id == asked.chat)).one()
        authors = list(session.scalars(select(Message.author_type).where(Message.conversation_id == asked.chat)))
    assert (state, authors[-1]) == ("agent", "agent")


def test_decline_reason_limit_is_200_or_fewer(asked):
    # Behaviour: exactly 200 characters is fine; 201 is refused with a message that says so.
    too_long = act(asked, "decline", {"reason": "x" * 201})
    assert too_long.status_code == 422
    assert too_long.json()["error"]["fields"][0]["message"] == "Keep the reason to 200 characters or fewer."

    just_right = act(asked, "decline", {"reason": "x" * 200})
    assert just_right.status_code == 200, just_right.text
