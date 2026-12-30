# The chat lines about a job's progress (Story 9.3, FR-34): "On the way: AC service.".
# A progress line is a NOTICE: it tells the Customer something, but it answers nothing. So an
# Agent reply that is owed stays owed (AR-12), and the chips of the last reply stay valid.
#
# The step tests use the shop of booking_helpers.py: the Owner is the one Technician, the Service
# is "Fan repair", and "now" is Mon 30 Nov 2026 00:00 IST, so a job at MON_10 is a job of today.
import uuid
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import MON_10, fixed_clock, make_shop, owner_actor
from tests.integration.test_agent_reply import FakeAI
from tests.integration.test_chat_messages import post
from tests.integration.test_chat_poll import conversation_of, poll
from tests.integration.test_chip_tap import PRICE_CHIP, agent_reply
from tests.integration.test_inbox_reply import messages, row, take_over
from tests.integration.test_jobs_api import _step, ravis_job
from tests.integration.test_new_booking_round import booked, flow_of, new_round
from tests.integration.test_tenant_isolation import _setup

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.bookings.models import Booking
from app.modules.inbox import conversation as lifecycle
from app.modules.inbox import service as inbox_service
from app.modules.inbox.models import Message
from app.modules.inbox.repository import ConversationRepository, MessageRepository, NewestSeqs
from app.modules.inbox.schemas import ChipRef

__all__ = ["fixed_clock", "ravis_job"]  # imported so pytest can find the fixtures by name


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


# --- Each step tells the Customer once -------------------------------------------------------


@dataclass
class ChatJob:
    """A job of today, booked from a chat, assigned to the Owner."""

    owner: TestClient
    customer: TestClient  # the Customer's browser: polls the Chat Page
    slug: str
    business_id: uuid.UUID
    conversation_id: uuid.UUID
    booking_id: str
    cursor: str  # the Customer's poll cursor from BEFORE any step

    def tap(self, step: str):
        return _step(self.owner, self.booking_id, step)

    def act(self, action: str):
        """Cancel or complete, from the Calendar."""
        return self.owner.post(f"/api/v1/bookings/{self.booking_id}/{action}")

    def lines(self) -> list[str]:
        return [m.body for m in messages(self.conversation_id) if m.author_type == "system"]


@pytest.fixture
def chat_job(fixed_clock, make_client, sign_up_owner) -> ChatJob:
    owner, business_id, service_id = make_shop(sign_up_owner)
    slug = _setup(owner)["chat_slug"]
    customer = make_client()
    post(customer, slug, "Fan not working")
    chat = conversation_of(business_id).id
    body = {"service_id": str(service_id), "starts_at": MON_10.isoformat()}
    booked = owner.post(f"/api/v1/inbox/conversations/{chat}/bookings", json=body)
    assert booked.status_code == 201, booked.text
    cursor = poll(customer, slug)["cursor"]
    return ChatJob(owner, customer, slug, business_id, chat, booked.json()["booking_id"], cursor)


def test_each_step_tells_the_customer(chat_job):
    # Behaviour: three taps, three lines; the Customer's next poll shows them all.
    assert [chat_job.tap(step).status_code for step in ("on_the_way", "started", "done")] == [200, 200, 200]
    after = poll(chat_job.customer, chat_job.slug, chat_job.cursor)
    assert [(m["author_type"], m["body"]) for m in after["messages"]] == [
        ("system", "On the way: Fan repair."),
        ("system", "Started: Fan repair."),
        ("system", "Done: Fan repair."),
    ]
    assert after["snapshot"]["conversation_state"] == "agent"  # a step does not take the chat


@pytest.mark.parametrize("step", ["on_the_way", "started", "done"])
def test_a_repeated_tap_tells_once(chat_job, step):
    # Behaviour: the second tap is a success, but it adds no second line.
    assert [chat_job.tap(step).status_code, chat_job.tap(step).status_code] == [200, 200]
    assert len(chat_job.lines()) == 1


def test_complete_from_the_calendar_tells_done(chat_job):
    # Behaviour: Staff complete the job; the Customer gets the same line as from the Jobs page.
    response = chat_job.act("complete")
    assert response.status_code == 200, response.text
    assert chat_job.lines() == ["Done: Fan repair."]


def test_done_and_complete_tell_once(chat_job):
    # Behaviour: the Technician was first. Staff get a 409, and the Customer no second line.
    assert chat_job.tap("done").status_code == 200
    assert chat_job.act("complete").status_code == 409
    assert chat_job.lines() == ["Done: Fan repair."]


def test_a_refused_step_tells_nothing(chat_job):
    # Behaviour: a step on a cancelled job is a 409, and the chat stays silent.
    assert chat_job.act("cancel").status_code == 200
    assert chat_job.tap("started").status_code == 409
    assert chat_job.lines() == []


def test_a_phone_in_job_writes_no_message(fixed_clock, ravis_job):
    # Behaviour: a phone-in Booking has no chat. Its steps work, and no Message is saved.
    owner, ravi, booking_id = ravis_job
    assert [_step(ravi, booking_id, s).status_code for s in ("on_the_way", "started")] == [200, 200]
    assert owner.post(f"/api/v1/bookings/{booking_id}/complete").status_code == 200
    with Session(get_engine()) as session:
        business_id = session.get(Booking, uuid.UUID(booking_id)).business_id
        count = select(func.count()).select_from(Message).where(Message.business_id == business_id)
        assert session.scalar(count) == 0


def test_no_line_no_step(chat_job, monkeypatch):
    # Behaviour: one transaction. If the line cannot be saved, the step is not saved.
    def broken(*_args):
        raise RuntimeError("no line")

    monkeypatch.setattr(inbox_service, "append", broken)
    with pytest.raises(RuntimeError, match="no line"):
        chat_job.tap("on_the_way")
    with Session(get_engine()) as session:
        assert session.get(Booking, uuid.UUID(chat_job.booking_id)).on_the_way_at is None


def test_a_step_keeps_a_handoff(chat_job):
    # Behaviour: a person has the chat. A step adds its line and leaves the state alone (AR-15).
    take_over(chat_job.business_id, chat_job.conversation_id)
    assert chat_job.tap("on_the_way").status_code == 200
    assert row(chat_job.conversation_id).state == "handoff"
    assert chat_job.lines() == ["On the way: Fan repair."]


def test_a_step_starts_no_agent_reply(chat_job, job_queue):
    # Behaviour: the Customer's own send asked for a reply already. A step asks for nothing.
    job_queue.calls.clear()
    assert chat_job.tap("on_the_way").status_code == 200
    assert job_queue.calls == []


# --- The Agent after a step ------------------------------------------------------------------


def test_thanks_after_a_done_job_gets_no_price(fixed_clock, chat):
    # Regression: "Thanks!" after a done job got a new "Accept ₹499" button for the same job.
    booking = booked(chat)
    with Session(get_engine()) as session, session.begin(), tenant_scope(chat.business_id):
        inbox_service.complete_booking(session, owner_actor(chat.business_id), booking.id)
    assert messages(chat.conversation_id)[-1].body.startswith("Done: ")
    chat.send("Thanks!")
    reply = chat.answer(messages(chat.conversation_id)[-1].seq)
    assert reply is not None and reply.author_type == "agent"
    assert reply.actions == []


def test_the_agent_knows_how_far_this_job_is(chat_job):
    # Behaviour (Story 9.3 review): the fact comes from the Booking, not from a line in the chat.
    assert flow_of(chat_job).prompt_blanks()["booking"] == "confirmed by the team"
    chat_job.tap("on_the_way")
    assert flow_of(chat_job).prompt_blanks()["booking"] == "confirmed, and the technician is on the way"


def test_an_old_jobs_step_says_nothing_about_the_new_job(chat_job):
    # Regression (Story 9.3 review): job A is on the way while the Customer asks for job B. The AI
    # must not read A's step as B's.
    new_round(chat_job)
    chat_job.tap("on_the_way")
    assert flow_of(chat_job).prompt_blanks()["booking"] == "none"


def test_the_browser_gets_no_new_booking_field(chat_job):
    # Behaviour: the progress in the Booking snapshot is for the Agent only (the chat has the line).
    chat_job.tap("on_the_way")
    booking = poll(chat_job.customer, chat_job.slug, None)["snapshot"]["booking"]
    assert set(booking) == {"state", "expires_at"}


def test_three_taps_on_a_slow_network(chat_job):
    answers = [chat_job.tap("started").status_code for _ in range(3)]
    assert answers == [200, 200, 200]
    assert len(chat_job.lines()) == 1
