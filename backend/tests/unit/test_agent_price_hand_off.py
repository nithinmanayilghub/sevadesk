# The code rule for a Price question (error discovery, 2027-01-02): the AI may not send it straight to
# the team. Code refuses, the AI writes the offer, and code adds the "Talk to the team" button.
# run_turn with a scripted AI. The Price quote and the budget meter are replaced: no database here.
import json
import time
import uuid
from datetime import UTC, datetime

import pytest

from app.modules.agent import turn
from app.modules.agent.ai import AIReply, ToolCall, Turn
from app.modules.agent.context import TurnFacts
from app.modules.agent.flow import BookingFlow
from app.modules.agent.metered import NoAIReply
from app.modules.agent.settle import Settled
from app.modules.bookings.schemas import QuoteOut

OFFER = "The team can answer price questions. Shall I connect you with them?"


class NamedAI:
    model_id = "fake"
    max_tokens = 100


def run(monkeypatch, *script: AIReply):
    """One turn at step price for "Can I get a discount?". Returns (result, record, calls)."""
    quote = QuoteOut(
        quote_id=uuid.uuid4(),
        service_id=uuid.uuid4(),
        price_paise=49900,
        expires_at=datetime(2027, 1, 8, tzinfo=UTC),
        accepted=False,
    )
    flow = BookingFlow(missing=(), services=(), quote=quote)
    answers, calls = iter(script), []

    def fake_metered_reply(*arguments, steps, may_call_tools, **_):
        calls.append((list(steps), may_call_tools))
        return next(answers)

    monkeypatch.setattr(turn, "metered_reply", fake_metered_reply)
    monkeypatch.setattr(turn, "cost_micro_usd", lambda *arguments: 0)
    monkeypatch.setattr(turn, "settle_tap", lambda conversation_id, current, tapped: Settled(current))
    facts = TurnFacts("Test Shop", [Turn("customer", "Can I get a discount?")], flow, [("Mon", True)])
    record = turn.TurnRecord(step_before=flow.step, step_after=flow.step)
    result = turn.run_turn(NamedAI(), uuid.uuid4(), uuid.uuid4(), facts, time.monotonic() + 15, record)
    return result, record, calls


def hand_off(reason: str) -> AIReply:
    return AIReply("", 1, 1, ToolCall("c1", "hand_off", {"reason": reason}))


def labels(result) -> list[str]:
    return [chip.label for chip in result.actions]


def test_price_question_is_refused_and_gets_an_offer_with_a_button(monkeypatch):
    # Behaviour: the chat stays with the Agent. The Price buttons stay, and one tap reaches the team.
    result, record, calls = run(monkeypatch, hand_off("price_question"), AIReply(OFFER, 1, 1))
    assert result.text == OFFER
    assert labels(result) == ["Accept ₹499", "No", "Talk to the team"]
    assert record.tool == "hand_off" and record.handoff_reason is None
    # The second call sees the refusal, and it cannot ask for a tool again.
    [step], may_call_tools = calls[1]
    assert step.is_error and "offer to connect them" in json.loads(step.result)["error"]
    assert may_call_tools is False


@pytest.mark.parametrize("reason", ["asked_for_person", "out_of_scope", "not_understood", "other_language", "bored"])
def test_every_other_reason_still_reaches_a_person_at_once(monkeypatch, reason):
    # Behaviour (FR-21): a Customer who wants a person always gets one, even when the AI's reason is odd.
    with pytest.raises(NoAIReply) as stopped:
        run(monkeypatch, hand_off(reason))
    assert stopped.value.reason == "hand_off"


def test_a_normal_price_reply_has_no_team_button(monkeypatch):
    result, _, _ = run(monkeypatch, AIReply("Please check the Price shown below.", 1, 1))
    assert labels(result) == ["Accept ₹499", "No"]
