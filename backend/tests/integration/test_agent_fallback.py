# The FR-22 fallback (story 6.2, AR-12, AR-15): when the Agent cannot answer, the Customer gets
# "We got your message. The team will reply soon." and the chat goes to a person (Handoff).
# One inbox function writes it, under the same check as a real reply, so it lands at most once.
import uuid

from sqlalchemy.orm import Session
from tests.integration.test_chat_messages import post
from tests.integration.test_chat_poll import conversation_of, poll
from tests.integration.test_inbox_reply import messages, row, take_over
from tests.integration.test_tenant_isolation import _setup

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.inbox import service

FR22 = "We got your message. The team will reply soon."


def fallback(chat, seq: int):
    """Run save_fallback_reply in its own transaction, as the worker does."""
    with tenant_scope(chat.business_id), Session(get_engine()) as session, session.begin():
        return service.save_fallback_reply(session, chat.conversation_id, seq)


def system_bodies(conversation_id: uuid.UUID) -> list[str]:
    return [m.body for m in messages(conversation_id) if m.author_type == "system"]


def test_fallback_saves_fr22_message_and_starts_handoff(chat):
    # Behaviour: the fallback is a system Message with the FR-22 text, and a person gets the chat.
    chat.send("one")
    saved = fallback(chat, 1)
    assert saved is not None
    assert (saved.author_type, saved.body, saved.lang, saved.seq) == ("system", FR22, "en", 2)
    assert row(chat.conversation_id).state == "handoff"


def test_fallback_during_handoff_saves_nothing(chat):
    # Behaviour: a person already has the chat, so the bot side sends nothing (FR-21).
    chat.send("one")
    take_over(chat.business_id, chat.conversation_id)
    assert fallback(chat, 1) is None
    assert system_bodies(chat.conversation_id) == []


def test_second_fallback_saves_nothing(chat):
    # Behaviour: the job and the guard may both try; only ONE FR-22 Message lands.
    chat.send("one")
    assert fallback(chat, 1) is not None
    assert fallback(chat, 1) is None
    assert system_bodies(chat.conversation_id) == [FR22]


def test_fallback_for_old_seq_saves_nothing(chat):
    # Behaviour: a newer Customer Message exists, so its own job (and guard) answers it.
    chat.send("one")
    chat.send("two")
    assert fallback(chat, 1) is None
    assert row(chat.conversation_id).state == "agent"


def test_poll_after_fallback_stops_still_working(make_client, sign_up_owner):
    # Behaviour: the Chat Page's poll sees the FR-22 Message, Handoff, and no reply pending,
    # so "Still working…" goes away.
    owner, business_id = sign_up_owner()
    slug = _setup(owner)["chat_slug"]
    customer = make_client()
    post(customer, slug, "one")
    conversation_id = conversation_of(business_id).id
    with tenant_scope(business_id), Session(get_engine()) as session, session.begin():
        assert service.save_fallback_reply(session, conversation_id, 1) is not None
    answer = poll(customer, slug)
    assert answer["snapshot"] == {"conversation_state": "handoff", "reply_pending": False}
    assert [(m["author_type"], m["body"]) for m in answer["messages"]][-1] == ("system", FR22)
