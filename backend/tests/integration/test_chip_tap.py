# A chip tap (Story 6.5, AR-13): the browser sends only WHICH chip (seq + index). inbox copies
# the real chip from the newest Agent reply onto the Customer Message. So a forged quote_id or
# Price can never get in: the server only copies what it saved itself.
import uuid

import pytest
from pydantic import TypeAdapter
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import owner_actor
from tests.integration.test_chat_messages import messages_url, post

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.core.tokens import new_token
from app.modules.inbox import agent_chat, service
from app.modules.inbox.schemas import ChatAction, ChatSendIn, ChipRef, MessageOut, SendMessageIn
from app.modules.inbox.webchat import VISITOR_COOKIE, WebchatChannel

PRICE_CHIP = {"type": "price", "quote_id": str(uuid.uuid4()), "label": "Accept ₹499"}
NO_CHIP = {"type": "action", "action": "no", "label": "No"}


def send(business_id, token: str, body: str, chip: ChipRef | None = None) -> MessageOut:
    data = ChatSendIn(body=body, client_message_id=uuid.uuid4(), chip=chip)
    with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
        message, _ = service.receive_message(session, WebchatChannel(token), data, "127.0.0.1")
        return message


def conversation_of(business_id, token: str) -> uuid.UUID:
    with Session(get_engine()) as session, tenant_scope(business_id):
        return WebchatChannel(token).find_conversation(session).id


def agent_reply(business_id, conversation_id, upto_seq: int, actions: list[dict] | None = None) -> int:
    """Save an Agent reply with these chips. Returns its seq."""
    with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
        chips = [TypeAdapter(ChatAction).validate_python(action) for action in actions or []]
        return agent_chat.save_agent_reply(session, conversation_id, upto_seq, "Fan repair is ₹499.", chips).seq


@pytest.fixture
def priced_chat(shop):
    """(business_id, token, agent_seq): a chat whose newest Message is an Agent reply with chips."""
    token = new_token()
    first = send(shop.business_id, token, "Fan not working")
    seq = agent_reply(shop.business_id, conversation_of(shop.business_id, token), first.seq, [PRICE_CHIP, NO_CHIP])
    return shop.business_id, token, seq


def test_tap_copies_the_real_chip(priced_chat):
    # Behaviour: the Customer Message gets the chip the SERVER saved, with its quote_id.
    business_id, token, agent_seq = priced_chat
    tapped = send(business_id, token, "Accept ₹499", ChipRef(seq=agent_seq, index=0))
    assert [chip.model_dump(mode="json") for chip in tapped.actions] == [PRICE_CHIP]


def test_tap_on_older_agent_message_is_plain_text(priced_chat):
    # Behaviour: a chip from an older Agent reply is stale: nothing is copied.
    business_id, token, agent_seq = priced_chat
    typed = send(business_id, token, "how long will it take?")
    agent_reply(business_id, conversation_of(business_id, token), typed.seq)  # a newer reply, no chips
    assert send(business_id, token, "Accept ₹499", ChipRef(seq=agent_seq, index=0)).actions == []


def test_tap_after_team_message_is_plain_text(priced_chat):
    # Behaviour: after a team member replies, the Agent's old chips copy nothing.
    business_id, token, agent_seq = priced_chat
    with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
        conversation_id = WebchatChannel(token).find_conversation(session).id
        team = SendMessageIn(body="I will call you.", client_message_id=uuid.uuid4())
        service.reply(session, owner_actor(business_id), conversation_id, team)
    assert send(business_id, token, "Accept ₹499", ChipRef(seq=agent_seq, index=0)).actions == []


@pytest.mark.parametrize("chip", ["bad_index", "unknown_seq", "own_seq"])
def test_tap_with_bad_index_or_seq_is_plain_text(client, shop, chip):
    # Behaviour: a forged tap through the HTTP route is a normal 201 with plain text, never a 500.
    first = post(client, shop.slug)
    assert first.status_code == 201, first.text
    token = client.cookies.get(VISITOR_COOKIE)
    agent_seq = agent_reply(shop.business_id, conversation_of(shop.business_id, token), 1, [PRICE_CHIP, NO_CHIP])
    ref = {
        "bad_index": {"seq": agent_seq, "index": 5},
        "unknown_seq": {"seq": 99, "index": 0},
        "own_seq": {"seq": 1, "index": 0},
    }
    body = {"body": "Accept ₹499", "client_message_id": str(uuid.uuid4()), "chip": ref[chip]}
    response = client.post(messages_url(shop.slug), json=body)
    assert response.status_code == 201, response.text
    assert response.json()["actions"] == []


def test_tap_saves_the_chips_own_label(priced_chat):
    # Behaviour (review fix): a crafted body cannot sit next to a real chip; the server saves the chip's label.
    business_id, token, agent_seq = priced_chat
    tapped = send(business_id, token, "Accept ₹1", ChipRef(seq=agent_seq, index=0))
    assert tapped.body == "Accept ₹499"


def test_index_above_nine_is_plain_text_too(client, shop):
    # Behaviour (review fix): any index past the chips is plain text (201), not a 422.
    assert post(client, shop.slug).status_code == 201
    body = {"body": "hi", "client_message_id": str(uuid.uuid4()), "chip": {"seq": 1, "index": 10}}
    response = client.post(messages_url(shop.slug), json=body)
    assert response.status_code == 201, response.text
    assert response.json()["actions"] == []
