# Unit tests for the turn's facts (story 6.11, AR-13): the history cap and the system prompt.
# read_facts itself needs a database: tests/integration/test_agent_context.py.
from app.modules.agent.ai import Turn
from app.modules.agent.context import HISTORY_CHAR_LIMIT, TurnFacts, cap_history, system_prompt
from app.modules.agent.steps import ServiceFact

FAN = ServiceFact("s1", "Fan repair")


def facts(services=(FAN,), missing=("phone",)) -> TurnFacts:
    return TurnFacts(
        business_name="Test Shop",
        turns=[Turn("customer", "Hi")],
        missing=list(missing),
        services=list(services),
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


def test_system_prompt_lists_services_without_price():
    text = system_prompt(facts(), ["phone"])
    assert "- s1: Fan repair" in text
    assert "Mon: open, Sun: closed" in text
    assert "Test Shop" in text


def test_system_prompt_says_none_without_services():
    assert "Services: none (do not ask which Service)" in system_prompt(facts(services=()), ["service_id"])


def test_system_prompt_step_follows_missing():
    # Behaviour: after a save, the prompt shows the NEW step and what is still missing.
    text = system_prompt(facts(), [])
    assert "Current step: price" in text
    assert "Still missing: none" in text
