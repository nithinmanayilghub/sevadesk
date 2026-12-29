# Unit tests for the turn's facts (story 6.11, AR-13): the history cap and the system prompt.
# read_facts itself needs a database: tests/integration/test_agent_facts.py.
# The flow's own blanks (step, missing, Services) are tested in test_agent_flow.py.
import uuid
from datetime import UTC, datetime, timedelta

from app.modules.agent.ai import Turn
from app.modules.agent.context import (
    HISTORY_CHAR_LIMIT,
    TAPPED_ACCEPT_TEXT,
    TAPPED_SLOT_TEXT,
    TEAM_CONFIRMED_TEXT,
    TEAM_DECLINED_TEXT,
    TurnFacts,
    as_turns,
    cap_history,
    offered_until,
    only_tapped,
    system_prompt,
    tapped_chip,
)
from app.modules.agent.flow import BookingFlow, ServiceFact
from app.modules.inbox.schemas import ActionChip, MessageOut, PriceChip, SlotChip

SERVICE_ID = uuid.UUID(int=1)
FAN = ServiceFact(SERVICE_ID, "Fan repair")


def flow(missing=("phone",)) -> BookingFlow:
    return BookingFlow(missing=tuple(missing), services=(FAN,))


def facts() -> TurnFacts:
    return TurnFacts(
        business_name="Test Shop",
        turns=[Turn("customer", "Hi")],
        flow=flow(),
        open_days=[("Mon", True), ("Sun", False)],
    )


def test_history_under_the_cap_is_unchanged():
    turns = [Turn("customer", "Hi"), Turn("business", "Hello"), Turn("customer", "Fan broken")]
    assert cap_history(turns) == turns


def test_oldest_turns_dropped_over_the_cap():
    # Behaviour: a long chat keeps its NEWEST Messages, so the prompt stays small (cost, AR-13).
    big = HISTORY_CHAR_LIMIT // 2 + 1
    turns = [Turn("customer", "a" * big), Turn("business", "b" * big), Turn("customer", "c" * big)]
    assert cap_history(turns) == [turns[-1]]


def test_newest_message_kept_even_when_too_long():
    # Behaviour: the Message the Agent must answer is never dropped.
    turns = [Turn("customer", "old"), Turn("customer", "x" * (HISTORY_CHAR_LIMIT + 1))]
    assert cap_history(turns) == [turns[-1]]


def test_system_prompt_has_business_facts_and_flow_blanks():
    text = system_prompt(facts(), flow())
    assert "Test Shop" in text
    assert "Mon: open, Sun: closed" in text
    assert f"- {SERVICE_ID}: Fan repair" in text
    assert "Current step: collect" in text
    assert "{" not in text  # every blank was filled


def test_system_prompt_follows_the_flow_it_is_given():
    # Behaviour: after a save, the 2nd call shows the NEW step, not the facts' old one (story 6.11).
    text = system_prompt(facts(), flow(missing=()))
    assert "Current step: price" in text
    assert "Still missing: none" in text


# ---------------------------------------------------------------- Price chip taps (Story 6.5 review)
QUOTE_ID = uuid.uuid4()
ACCEPT = PriceChip(type="price", quote_id=QUOTE_ID, label="Accept ₹499")


def msg(seq: int, author: str, body: str, actions=()) -> MessageOut:
    return MessageOut(
        seq=seq,
        author_type=author,
        body=body,
        lang="en",
        client_message_id=None,
        actions=list(actions),
        created_at="2026-12-07T10:00:00Z",
    )


def test_tapped_price_message_reaches_the_ai_without_the_amount():
    # Behaviour: the model never sees the Price, not even in the chat history (AR-13).
    turns = as_turns([msg(1, "agent", "Please check the price."), msg(2, "customer", "Accept ₹499", [ACCEPT])])
    assert turns[-1] == Turn("customer", TAPPED_ACCEPT_TEXT)
    assert "499" not in TAPPED_ACCEPT_TEXT


def test_tap_then_typed_text_still_counts():
    # Behaviour: a tap followed fast by "ok" is one turn; the tap is not lost.
    history = [msg(1, "agent", "Price?"), msg(2, "customer", "Accept ₹499", [ACCEPT]), msg(3, "customer", "ok")]
    assert tapped_chip(history) == ACCEPT


def test_tap_before_a_business_message_does_not_count():
    # Behaviour: a tap already answered by an older turn is not used again.
    history = [msg(1, "customer", "Accept ₹499", [ACCEPT]), msg(2, "agent", "Thanks"), msg(3, "customer", "ok")]
    assert tapped_chip(history) is None


def test_no_tap_is_not_an_accept():
    # Behaviour: a "No" tap is not an accept: only a Price chip carries a quote id.
    no = ActionChip(type="action", action="no", label="No")
    history = [msg(1, "agent", "Price?"), msg(2, "customer", "No", [no])]
    assert not isinstance(tapped_chip(history), PriceChip)


def test_only_tapped():
    # Regression: after a tapped Accept the AI sometimes called hand_off. A tap alone never asks for a
    # person, so the turn gives the AI no tools then. Typed words in the same turn keep them.
    accept, time = Turn("customer", TAPPED_ACCEPT_TEXT), Turn("customer", TAPPED_SLOT_TEXT)
    typed, reply = Turn("customer", "I want a person"), Turn("business", "Please tap Accept.")
    assert only_tapped([typed, reply, accept])
    assert only_tapped([reply, time])
    assert not only_tapped([reply, typed, accept])
    assert not only_tapped([reply, accept, typed])
    assert not only_tapped([accept, reply, typed])
    assert not only_tapped([accept, reply])  # nothing new from the Customer
    assert not only_tapped([])


def test_newest_tap_wins():
    # Behaviour: "Accept" then "No" in one turn means No: only the newest tap counts.
    no = ActionChip(type="action", action="no", label="No")
    history = [msg(1, "agent", "Price?"), msg(2, "customer", "Accept ₹499", [ACCEPT]), msg(3, "customer", "No", [no])]
    assert tapped_chip(history) == no


# ---------------------------------------------------------------- offered_until (Story 6.6)
def slot(hour: int) -> SlotChip:
    return SlotChip(type="slot", starts_at=datetime(2026, 12, 9, tzinfo=UTC) + timedelta(hours=hour), label="x")


def test_offered_until():
    # Behaviour: "Other times" starts after the LAST time in the NEWEST reply with Slot chips.
    other = ActionChip(type="action", action="other_times", label="Other times")
    history = [
        msg(1, "agent", "Times", [slot(1), slot(2)]),
        msg(2, "agent", "More times", [slot(5), slot(6), other]),
        msg(3, "customer", "Other times", [other]),
    ]
    assert offered_until(history) == slot(6).starts_at
    assert offered_until([msg(1, "agent", "Hi"), msg(2, "customer", "ok")]) is None


def test_tapped_slot_message_reaches_the_ai_without_the_time():
    # Behaviour: the model never sees the tapped time, not even in the history (AR-13).
    tap = slot(1)
    turns = as_turns([msg(1, "agent", "Pick a time."), msg(2, "customer", "Tomorrow 10:00 am", [tap])])
    assert turns[-1] == Turn("customer", TAPPED_SLOT_TEXT)
    assert "10:00" not in TAPPED_SLOT_TEXT


def test_decision_lines_reach_the_ai_without_the_time():
    # Behaviour (Story 6.8): the team's Confirmed / Declined line holds a time and a reason; the
    # AI sees only a neutral line, never the time (AR-13).
    confirmed = msg(3, "system", "Confirmed: Fan repair, Mon, 30 Nov, 10:00 am.")
    declined = msg(4, "system", "Test Shop can't take this request. Reason: Busy at 4 pm.")
    turns = as_turns([confirmed, declined])
    assert turns == [Turn("business", TEAM_CONFIRMED_TEXT), Turn("business", TEAM_DECLINED_TEXT)]
    assert not any(char.isdigit() for char in TEAM_CONFIRMED_TEXT + TEAM_DECLINED_TEXT)


def test_other_system_lines_are_unchanged():
    # Behaviour: only the decision lines change; the FR-22 line and Customer text stay as they are.
    fallback = msg(1, "system", "We got your message. The team will reply soon.")
    typed = msg(2, "customer", "Confirmed: I will be home.")  # a Customer can type the same words
    assert [turn.text for turn in as_turns([fallback, typed])] == [fallback.body, typed.body]
