# The slot and sent steps in a turn (Story 6.6, FR-16a, AR-13, AR-14). CODE reads the free times,
# builds the Slot chips, and makes the Booking Request on a tap; the model never sees a time and
# cannot book. The turn runs through reply.answer, the worker's own code.
#
# The shop: the chat fixture's Business (one Owner = the one Technician), a 60-min Service from
# save_all_details, open Mon-Sat 10:00-18:00 in India. "Now" is Mon 30 Nov 2026 00:00 IST.
import logging
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import NOW, book, fixed_clock, owner_actor  # noqa: F401
from tests.integration.test_agent_price import SystemRecordingAI, newest, quotes
from tests.integration.test_agent_reply import RecordingAI, StubAI, save_all_details, system_bodies, turn_lines
from tests.integration.test_chat_poll import conversation_of
from tests.integration.test_inbox_reply import take_over
from tests.integration.test_tenant_isolation import HOURS_WEEK

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.agent import reply as agent_reply
from app.modules.agent.settle import NO_OTHER_SLOT_TEXT, SLOT_TAKEN_TEXT
from app.modules.bookings import service as bookings_service
from app.modules.bookings.models import Booking
from app.modules.business import service as business_service
from app.modules.business.schemas import WeekIn
from app.modules.inbox.agent_chat import HANDOFF_STARTED_TEXT
from app.modules.inbox.schemas import ChipRef

pytestmark = pytest.mark.usefixtures("fixed_clock")

TALK_TO_TEAM = {"type": "action", "action": "talk_to_team", "label": "Talk to the team"}
OTHER_TIMES = {"type": "action", "action": "other_times", "label": "Other times"}
CLOSED_WEEK = dict.fromkeys(HOURS_WEEK)
ONE_HOUR_MONDAY = CLOSED_WEEK | {"monday": {"start_time": "10:00", "end_time": "11:00"}}


def set_hours(chat, week: dict) -> None:
    actor = owner_actor(chat.business_id)
    with tenant_scope(chat.business_id), Session(get_engine()) as session, session.begin():
        business_service.replace_working_hours(session, actor, WeekIn.model_validate(week))


def at_slot(chat, week: dict | None = HOURS_WEEK, ai=None) -> list[dict]:
    """Details saved, Price shown, Accept tapped. Returns the chips under the reply after Accept."""
    if week is not None:
        set_hours(chat, week)
    chat.send("That is all")
    save_all_details(chat)
    chat.answer(1)
    chat.send("Accept ₹499", chip=ChipRef(seq=newest(chat).seq, index=0))
    chat.answer(newest(chat).seq, ai)
    return newest(chat).actions


def tap(chat, index: int, ai=None) -> None:
    """The Customer taps chip `index` under the newest Agent reply, then the turn runs."""
    reply = newest(chat)
    chat.send(reply.actions[index]["label"], chip=ChipRef(seq=reply.seq, index=index))
    chat.answer(newest(chat).seq, ai)


def starts(chips: list[dict]) -> list[datetime]:
    return [datetime.fromisoformat(chip["starts_at"]) for chip in chips if chip["type"] == "slot"]


def bookings_of(chat) -> list[Booking]:
    with Session(get_engine()) as session:
        return list(session.scalars(select(Booking).where(Booking.conversation_id == chat.conversation_id)))


def test_accept_reply_shows_slot_chips(chat):
    # Behaviour: after Accept, the reply has the first 4 free times as chips, then "Other times".
    # The model's system prompt never holds a time (AR-13): the chips show them.
    ai = SystemRecordingAI()
    chips = at_slot(chat, ai=ai)
    assert [chip["type"] for chip in chips] == ["slot"] * 4 + ["action"]
    assert chips[-1] == OTHER_TIMES
    assert chips[0]["label"] == "Today 10:00 am"
    assert ai.systems and "Current step: slot" in ai.systems[0]
    for chip in chips[:4]:
        assert all(chip["label"] not in system and chip["starts_at"] not in system for system in ai.systems)


def test_slot_tap_makes_request(chat, caplog):
    # Behaviour: a tap on a time makes ONE requested Booking at that time; the step is now sent.
    chips = at_slot(chat)
    with caplog.at_level(logging.INFO):
        tap(chat, 0)
    [booking] = bookings_of(chat)
    assert (booking.state, booking.starts_at) == ("requested", starts(chips)[0])
    assert booking.quote_id == quotes(chat)[0].id
    assert newest(chat).author_type == "agent" and newest(chat).actions == []
    assert turn_lines(caplog)[-1].step_after == "sent"


def test_other_times_shows_later_slots(chat):
    # Behaviour: "Other times" shows the next free times, after the last one already shown.
    first = starts(at_slot(chat))
    tap(chat, 4)
    later = starts(newest(chat).actions)
    assert later and later[0] > first[-1]


def test_slot_taken_says_sorry_with_new_chips(chat):
    # Behaviour: the time was taken between the reply and the tap -> the fixed "Sorry" copy and
    # new chips, with NO AI call (code knows what happened; nothing to word).
    old = starts(at_slot(chat))
    book(chat.business_id, quotes(chat)[0].service_id, old[0], "confirmed")
    ai = RecordingAI()
    tap(chat, 0, ai)
    assert newest(chat).body == SLOT_TAKEN_TEXT
    new = starts(newest(chat).actions)
    assert new and old[0] not in new
    assert ai.offered == []
    assert bookings_of(chat) == []


def test_taken_with_no_other_slot(chat):
    # Behaviour: the only free time was taken -> say so, and offer only "Talk to the team".
    [only] = starts(at_slot(chat, ONE_HOUR_MONDAY))
    book(chat.business_id, quotes(chat)[0].service_id, only, "confirmed")
    tap(chat, 0)
    assert newest(chat).body == NO_OTHER_SLOT_TEXT
    assert newest(chat).actions == [TALK_TO_TEAM]


def test_no_free_slot_shows_talk_to_team(chat):
    # Behaviour: no Working Hours, so no free time: the only chip is "Talk to the team".
    assert at_slot(chat, week=None) == [TALK_TO_TEAM]


def test_talk_to_team_tap_hands_off(chat, caplog):
    # Behaviour: the tap hands the chat to a person, with the Handoff copy. No AI call. The turn
    # line names the reason, like the AI's own hand_off (Story 6.7).
    at_slot(chat, week=None)
    ai = RecordingAI()
    with caplog.at_level(logging.INFO):
        tap(chat, 0, ai)
    assert turn_lines(caplog)[-1].handoff_reason == "asked_for_person"
    assert conversation_of(chat.business_id).state == "handoff"
    assert system_bodies(chat)[-1] == HANDOFF_STARTED_TEXT
    assert ai.offered == []


def test_slot_tap_after_take_over_books_nothing(chat, monkeypatch, caplog):
    # Behaviour (FR-21): a person takes the chat after the turn read its facts -> no Booking, no reply.
    at_slot(chat)
    real_read_facts = agent_reply.read_facts

    def read_then_take_over(*arguments):
        facts = real_read_facts(*arguments)
        take_over(chat.business_id, chat.conversation_id)  # committed in its own transaction
        return facts

    monkeypatch.setattr(agent_reply, "read_facts", read_then_take_over)
    with caplog.at_level(logging.INFO):
        tap(chat, 0)
    assert bookings_of(chat) == []
    assert newest(chat).author_type == "customer"
    assert turn_lines(caplog)[-1].outcome == "hand_off"
    assert turn_lines(caplog)[-1].handoff_reason == "chat_taken"  # nobody asked: a person took the chat


def test_request_limit_hands_off(chat, monkeypatch, caplog):
    # Behaviour (anti-hoarding): over a limit -> no Booking, a person takes over, and the log line
    # names the limit only: never the IP hash or an id (AD-13).
    at_slot(chat)
    monkeypatch.setattr(bookings_service, "MAX_OPEN_REQUESTS_PER_VISITOR", 0)
    with caplog.at_level(logging.INFO):
        tap(chat, 0)
    assert bookings_of(chat) == []
    assert conversation_of(chat.business_id).state == "handoff"
    [line] = [r for r in caplog.records if r.getMessage() == "booking request refused"]
    assert line.limit == "visitor"
    assert turn_lines(caplog)[-1].handoff_reason == "open_request_limit"  # not a take-over
    conversation = conversation_of(chat.business_id)
    fields = str(vars(line))
    assert conversation.client_ip_hash not in fields and str(chat.conversation_id) not in fields


def test_reply_failure_keeps_booking(chat):
    # Behaviour (AR-4): the Request is saved in its own transaction, BEFORE the AI call. An AI
    # failure after it sends the fallback copy, and the Booking stays.
    at_slot(chat)
    tap(chat, 0, StubAI(None))
    [booking] = bookings_of(chat)
    assert booking.state == "requested"
    with tenant_scope(chat.business_id), Session(get_engine()) as session:
        assert bookings_service.chat_booking(session, chat.conversation_id).state == "requested"


def test_after_request_expires_customer_gets_new_price_and_can_book(chat, monkeypatch):
    # Regression (final review): the team did not answer in 12 h, so the request expired. The quote
    # (24 h) is used up: the Customer sees a NEW Price, accepts it, taps a time, and a new request
    # is really saved. Never "request sent" with no Booking.
    at_slot(chat)
    tap(chat, 0)
    monkeypatch.setattr(business_service, "_now", lambda: NOW + timedelta(hours=13))
    chat.send("hi, any update?")
    chat.answer(newest(chat).seq)
    old_quote, new_quote = quotes(chat)
    assert newest(chat).actions[0] == {"type": "price", "quote_id": str(new_quote.id), "label": "Accept ₹499"}
    chat.send("Accept ₹499", chip=ChipRef(seq=newest(chat).seq, index=0))
    chat.answer(newest(chat).seq)
    tap(chat, 0)
    states = sorted(b.state for b in bookings_of(chat))
    assert states == ["requested", "requested"]  # the old row is effectively expired (worked out on read)
    assert {b.quote_id for b in bookings_of(chat)} == {old_quote.id, new_quote.id}


def test_other_times_with_no_later_time_shows_the_earlier_ones(chat):
    # Regression (final review): every time after the shown ones was taken. "Other times" must
    # show the earlier free times again, never "no free time" while times are free.
    # Open 10:00-13:00, a 60-min Service, starts every 30 min: 10:00 10:30 11:00 11:30 12:00.
    three_hours = CLOSED_WEEK | {"monday": {"start_time": "10:00", "end_time": "13:00"}}
    first = starts(at_slot(chat, three_hours))  # the first 4, then "Other times"
    assert len(first) == 4 and newest(chat).actions[-1] == OTHER_TIMES
    book(chat.business_id, quotes(chat)[0].service_id, first[-1] + timedelta(minutes=30), "confirmed")
    tap(chat, 4)
    again = starts(newest(chat).actions)
    assert again and set(again) <= set(first)  # 12:00 is gone, and so is 11:30 (it overlaps)
    assert TALK_TO_TEAM not in newest(chat).actions


def test_talk_to_team_tap_writes_nothing_first(chat, monkeypatch):
    # Behaviour (settle-the-tap refactor): "Talk to the team" is settled FIRST. Even when the quote
    # expired in between (so the chat is back at price), the tap hands off and writes no new quote.
    at_slot(chat, week=None)
    monkeypatch.setattr(business_service, "_now", lambda: NOW + timedelta(hours=25))
    tap(chat, 0)
    assert conversation_of(chat.business_id).state == "handoff"
    assert len(quotes(chat)) == 1
