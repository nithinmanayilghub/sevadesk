# Unit tests for the turn's facts (story 6.11, AR-13): the history cap and the system prompt.
# read_facts itself needs a database: tests/integration/test_agent_facts.py.
# The flow's own blanks (step, missing, Services) are tested in test_agent_flow.py.
from app.modules.agent.ai import Turn
from app.modules.agent.context import HISTORY_CHAR_LIMIT, TurnFacts, cap_history, system_prompt
from app.modules.agent.flow import BookingFlow, ServiceFact

FAN = ServiceFact("s1", "Fan repair")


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
    assert "- s1: Fan repair" in text
    assert "Current step: collect" in text
    assert "{" not in text  # every blank was filled


def test_system_prompt_follows_the_flow_it_is_given():
    # Behaviour: after a save, the 2nd call shows the NEW step, not the facts' old one (story 6.11).
    text = system_prompt(facts(), flow(missing=()))
    assert "Current step: price" in text
    assert "Still missing: none" in text
