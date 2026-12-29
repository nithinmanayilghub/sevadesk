# The Price step (Story 6.5, AR-13): CODE makes the quote and the Price chips; the model never
# sees the Price; only a real chip tap accepts it. The turn runs through reply.answer, the
# worker's own code.
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from tests.integration.test_agent_reply import (
    RecordingAI,
    add_service,
    fallback_reasons,
    save_all_details,
    system_bodies,
    turn_lines,
)
from tests.integration.test_inbox_reply import messages, take_over

from app.core.db import get_engine
from app.modules.agent import reply as agent_reply
from app.modules.agent.adapters.fake import FakeAI
from app.modules.agent.ai import ToolCall
from app.modules.bookings import service as bookings_service
from app.modules.bookings.models import PriceQuote
from app.modules.business import service as business_service
from app.modules.business.models import Service
from app.modules.inbox.agent_chat import AGENT_FALLBACK_TEXT
from app.modules.inbox.schemas import ChipRef

NO_CHIP = {"type": "action", "action": "no", "label": "No"}


def price_chip(quote_id) -> dict:
    return {"type": "price", "quote_id": str(quote_id), "label": "Accept ₹499"}


def quotes(chat) -> list[PriceQuote]:
    """This chat's quotes, oldest first (a direct read, no tenant rules)."""
    with Session(get_engine()) as session:
        query = select(PriceQuote).where(PriceQuote.conversation_id == chat.conversation_id)
        return list(session.scalars(query.order_by(PriceQuote.id)))


def newest(chat):
    return messages(chat.conversation_id)[-1]


def at_price(chat) -> None:
    """All details saved, one Customer Message, one turn: the reply carries the Price chips."""
    chat.send("That is all")
    save_all_details(chat)
    chat.answer(1)


def tap_accept(chat, seq: int) -> None:
    """The Customer taps chip 0 (Accept) under the Agent reply at seq, then the turn runs."""
    chat.send("Accept ₹499", chip=ChipRef(seq=seq, index=0))
    chat.answer(newest(chat).seq)


class SystemRecordingAI(FakeAI):
    """A FakeAI that keeps each system prompt it was sent."""

    def __init__(self, script=()):
        super().__init__(script=script)
        self.systems: list[str] = []

    def reply(self, system, turns, timeout_seconds, tools=(), steps=(), may_call_tools=True):
        self.systems.append(system)
        return super().reply(system, turns, timeout_seconds, tools, steps, may_call_tools)


def test_price_step_reply_carries_price_chips(chat):
    # Behaviour: details complete -> code makes ONE quote and puts "Accept ₹499" and "No" on the reply.
    at_price(chat)
    [quote] = quotes(chat)
    assert newest(chat).author_type == "agent"
    assert newest(chat).actions == [price_chip(quote.id), NO_CHIP]


def test_repeated_turn_reuses_the_quote(chat):
    # Behaviour: a second turn at price shows the same quote; no new row.
    at_price(chat)
    chat.send("ok?")
    chat.answer(newest(chat).seq)
    [quote] = quotes(chat)
    assert newest(chat).actions == [price_chip(quote.id), NO_CHIP]


def test_details_completed_this_turn_get_price_chips(chat):
    # Behaviour: the tool saves the last detail in this turn -> this reply already has the Price chips.
    service_id = add_service(chat.business_id)
    chat.send("Asha, 98765 43210, Flat 4, fan noise, AC repair")
    details = {"name": "Asha", "phone": "98765 43210", "address": "Flat 4", "problem": "Fan noise"}
    chat.answer(1, FakeAI(script=[ToolCall("c1", "save_booking_details", details | {"service_id": service_id})]))
    [quote] = quotes(chat)
    assert newest(chat).actions == [price_chip(quote.id), NO_CHIP]


def test_tap_accept_marks_quote_accepted(chat, caplog):
    # Behaviour: a real tap accepts the quote; the step moves price -> slot; the Price chips go away.
    # (Story 6.6 puts time chips there: see test_agent_slots.py.)
    at_price(chat)
    with caplog.at_level(logging.INFO):
        tap_accept(chat, newest(chat).seq)
    [quote] = quotes(chat)
    assert quote.accepted_at is not None
    assert (turn_lines(caplog)[-1].step_before, turn_lines(caplog)[-1].step_after) == ("price", "slot")
    assert newest(chat).author_type == "agent"
    assert not any(action["type"] == "price" for action in newest(chat).actions)


def test_accept_tap_gives_the_ai_no_tools(chat):
    # Regression: the AI handed a Customer who only tapped Accept to a person. Code already did the
    # work of the tap, so the AI only words the reply. Typed words in the same turn keep the tools.
    at_price(chat)
    ai = RecordingAI()
    chat.send("Accept ₹499", chip=ChipRef(seq=newest(chat).seq, index=0))
    chat.answer(newest(chat).seq, ai=ai)
    assert ai.may_call_tools == [False]
    assert newest(chat).author_type == "agent"


def test_accept_tap_with_typed_words_keeps_the_tools(chat):
    # Behaviour: a Customer who also asks for a person must still get one.
    at_price(chat)
    ai = RecordingAI()
    chat.send("Accept ₹499", chip=ChipRef(seq=newest(chat).seq, index=0))
    chat.send("I want to talk to a person")
    chat.answer(newest(chat).seq, ai=ai)
    assert ai.may_call_tools == [True]


def test_typed_accept_text_does_not_accept(chat):
    # Behaviour: typing the words is not a tap: nothing is accepted (AR-13).
    at_price(chat)
    chat.send("Accept ₹499")
    chat.answer(newest(chat).seq)
    [quote] = quotes(chat)
    assert quote.accepted_at is None


def test_no_tool_can_accept(chat):
    # Behaviour: at price the AI is offered hand_off only: no tool exists that could accept.
    chat.send("That is all")
    save_all_details(chat)
    ai = RecordingAI()
    chat.answer(1, ai)
    assert ai.offered == [["hand_off"]]


def test_expired_quote_tap_makes_a_new_quote(chat, monkeypatch):
    # Behaviour: a tap after expiry accepts nothing; a fresh quote and fresh chips go out.
    at_price(chat)
    [old] = quotes(chat)
    later = datetime.now(UTC) + bookings_service.QUOTE_TTL + timedelta(hours=1)
    monkeypatch.setattr(business_service, "_now", lambda: later)
    tap_accept(chat, newest(chat).seq)
    old_row, new_row = quotes(chat)
    assert old_row.id == old.id and old_row.accepted_at is None
    assert new_row.accepted_at is None
    assert newest(chat).actions == [price_chip(new_row.id), NO_CHIP]


def test_price_never_in_prompt(chat):
    # Behaviour: the system prompt at step price holds no amount (AR-13).
    chat.send("That is all")
    save_all_details(chat)
    ai = SystemRecordingAI()
    chat.answer(1, ai)
    assert ai.systems and all("499" not in system for system in ai.systems)
    assert "Current step: price" in ai.systems[0]


def test_quote_db_error_is_tool_failed(chat, monkeypatch, caplog):
    # Behaviour: a database error while making the quote ends the turn with the FR-22 copy.
    def broken(*args, **kwargs):
        raise OperationalError("SELECT", {}, Exception("lock timeout"))

    monkeypatch.setattr(bookings_service, "quote_price", broken)
    chat.send("That is all")
    save_all_details(chat)
    with caplog.at_level(logging.INFO):
        chat.answer(1)
    assert system_bodies(chat) == [AGENT_FALLBACK_TEXT]
    assert fallback_reasons(caplog) == ["tool_failed"]
    assert quotes(chat) == []


def test_new_service_this_turn_gets_its_own_price(chat):
    # Behaviour (review fix): Service A had a quote; the Owner turns A off; the Customer picks B in this turn.
    # The reply shows B's Price, never A's old chip.
    chat.send("That is all")
    save_all_details(chat)
    chat.answer(1)
    [old] = quotes(chat)
    with Session(get_engine()) as session, session.begin():
        session.get(Service, old.service_id).is_active = False
    other = add_service(chat.business_id, "Fan repair")  # 49900 paise too, so the label is the same
    chat.send("Fan repair then")
    chat.answer(newest(chat).seq, FakeAI(script=[ToolCall("c1", "save_booking_details", {"service_id": other})]))
    old_row, new_row = quotes(chat)
    assert str(new_row.service_id) == other
    assert newest(chat).actions == [price_chip(new_row.id), NO_CHIP]


def test_tap_then_quick_typed_text_still_accepts(chat):
    # Behaviour (review fix): Accept, then "ok" before the job runs: one turn answers both, and the tap counts.
    at_price(chat)
    chat.send("Accept ₹499", chip=ChipRef(seq=newest(chat).seq, index=0))
    chat.send("ok")
    chat.answer(newest(chat).seq)
    [quote] = quotes(chat)
    assert quote.accepted_at is not None


def test_no_tap_keeps_the_price_and_offers_hand_off(chat):
    # Behaviour (FR-20): a "No" tap accepts nothing and keeps the same Price; the AI can still hand off.
    at_price(chat)
    [quote] = quotes(chat)
    chat.send("No", chip=ChipRef(seq=newest(chat).seq, index=1))
    ai = RecordingAI()
    chat.answer(newest(chat).seq, ai)
    assert quotes(chat)[0].accepted_at is None and len(quotes(chat)) == 1
    assert ai.offered == [["hand_off"]]
    assert newest(chat).actions == [price_chip(quote.id), NO_CHIP]


def test_tap_after_take_over_accepts_nothing(chat, monkeypatch, caplog):
    # Behaviour (FR-21, 2026-12-07 refactor): a person takes the chat after the turn read its facts.
    # Code acts on nothing: the tap does not accept the quote, and no reply is saved.
    at_price(chat)
    [quote] = quotes(chat)
    real_read_facts = agent_reply.read_facts

    def read_then_take_over(*arguments):
        facts = real_read_facts(*arguments)
        take_over(chat.business_id, chat.conversation_id)  # committed in its own transaction
        return facts

    monkeypatch.setattr(agent_reply, "read_facts", read_then_take_over)
    with caplog.at_level(logging.INFO):
        tap_accept(chat, newest(chat).seq)
    assert quotes(chat)[0].accepted_at is None and quotes(chat)[0].id == quote.id
    assert newest(chat).author_type == "customer"  # nothing from the Agent
    assert turn_lines(caplog)[-1].outcome == "hand_off"
    assert turn_lines(caplog)[-1].handoff_reason == "chat_taken"
