# The chat lines about a job's progress (Story 9.3, FR-34): "On the way: AC service.".
# A progress line is a NOTICE: it tells the Customer something, but it answers nothing. So an
# Agent reply that is owed stays owed (AR-12), and the chips of the last reply stay valid.
from sqlalchemy.orm import Session
from tests.integration.test_agent_reply import FakeAI
from tests.integration.test_chat_messages import post
from tests.integration.test_chat_poll import conversation_of, poll
from tests.integration.test_chip_tap import PRICE_CHIP, agent_reply
from tests.integration.test_inbox_reply import messages

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.inbox import conversation as lifecycle
from app.modules.inbox.models import Message
from app.modules.inbox.repository import ConversationRepository, MessageRepository, NewestSeqs
from app.modules.inbox.schemas import ChipRef


def _system_line(business_id, conversation_id, *, is_notice: bool) -> None:
    """Save one system line at the end of the chat, in its own transaction."""
    with Session(get_engine()) as session, session.begin(), tenant_scope(business_id):
        row = ConversationRepository(session).lock(conversation_id)
        line = Message(author_type="system", body="On the way: AC repair.", lang="en", is_notice=is_notice)
        lifecycle.append(session, row, line)


def _newest(chat) -> NewestSeqs:
    with Session(get_engine()) as session, tenant_scope(chat.business_id):
        return MessageRepository(session).newest_seqs(chat.conversation_id)


def test_a_notice_does_not_answer_the_customer(chat):
    # Behaviour: after "question, notice", the Agent still owes the reply.
    chat.send("Can you also check the fan?")
    _system_line(chat.business_id, chat.conversation_id, is_notice=True)
    assert _newest(chat) == NewestSeqs(customer=1, reply=0)
    assert lifecycle.reply_pending("agent", _newest(chat)) is True


def test_a_plain_system_line_still_counts_as_a_reply(chat):
    # Behaviour: every other system line (e.g. the fallback) works as before.
    chat.send("Can you also check the fan?")
    _system_line(chat.business_id, chat.conversation_id, is_notice=False)
    assert lifecycle.reply_pending("agent", _newest(chat)) is False


def test_a_notice_during_the_agents_turn_keeps_the_reply(chat):
    # Behaviour: the Technician taps WHILE the AI is thinking; the Customer still gets the answer.
    chat.send("Can you also check the fan?")
    tap = FakeAI(on_reply=lambda: _system_line(chat.business_id, chat.conversation_id, is_notice=True))
    saved = chat.answer(1, tap)
    assert saved is not None and saved.author_type == "agent"
    assert [m.author_type for m in messages(chat.conversation_id)] == ["customer", "system", "agent"]


def test_chips_stay_valid_after_a_notice(chat):
    # Behaviour: the Customer taps a chip just after a notice landed; the tap still counts.
    chat.send("Fan not working")
    agent_seq = agent_reply(chat.business_id, chat.conversation_id, 1, [PRICE_CHIP])
    _system_line(chat.business_id, chat.conversation_id, is_notice=True)
    chat.send("Accept ₹499", chip=ChipRef(seq=agent_seq, index=0))
    assert messages(chat.conversation_id)[-1].actions == [PRICE_CHIP]


def test_the_browser_gets_the_line_but_not_the_flag(client, shop):
    # Behaviour: the Chat Page shows the line. is_notice is for our own code only.
    post(client, shop.slug, "Fan not working")
    _system_line(shop.business_id, conversation_of(shop.business_id).id, is_notice=True)
    answer = poll(client, shop.slug)
    assert answer["messages"][-1]["body"] == "On the way: AC repair."
    assert "is_notice" not in answer["messages"][-1]
    assert answer["snapshot"]["reply_pending"] is True
