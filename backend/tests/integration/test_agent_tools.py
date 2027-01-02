# Integration tests: the Agent's tools (stories 6.4, 6.11). The AI asks for a tool; our code runs it
# with run_tool and sends the result back in the next AI call. Each tool call is its own short
# transaction (AR-4). Only the tools the chat's step allows can run (AR-13).
import json
import logging
import uuid

import pytest
from sqlalchemy.orm import Session
from tests.integration.booking_helpers import fixed_clock, make_shop
from tests.integration.test_agent_reply import save_all_details
from tests.integration.test_inbox_list import new_chat

from app.core.db import get_engine
from app.core.tenancy import tenant_scope
from app.modules.agent.ai import ToolCall
from app.modules.agent.flow import ALLOWED_TOOLS
from app.modules.agent.tools import HANDOFF_REASONS, TOOLS, ToolOutcome, handoff_reason, run_tool, tools_for
from app.modules.inbox.models import Conversation

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name

COLLECT = ALLOWED_TOOLS["collect"]


def run(business_id: uuid.UUID, chat: uuid.UUID, tool: str, allowed=COLLECT, **arguments) -> ToolOutcome:
    """One tool call, as the turn runs it: inside the chat's Business."""
    with tenant_scope(business_id):
        return run_tool(chat, ToolCall("c1", tool, arguments), allowed)


def call(business_id: uuid.UUID, chat: uuid.UUID, tool: str, **arguments):
    """The ToolStep only: what the AI reads back."""
    return run(business_id, chat, tool, **arguments).step


def test_three_tools_are_defined():
    assert [tool.name for tool in TOOLS] == ["save_booking_details", "start_new_booking", "hand_off"]


def test_hand_off_requires_a_known_reason():
    # Behaviour (Story 6.7, FR-21): hand_off must say why, as one of five fixed words.
    [spec] = [tool for tool in TOOLS if tool.name == "hand_off"]
    assert spec.parameters["required"] == ["reason"]
    assert spec.parameters["properties"]["reason"]["enum"] == list(HANDOFF_REASONS)
    assert HANDOFF_REASONS == (
        "asked_for_person",
        "price_question",
        "out_of_scope",
        "not_understood",
        "other_language",
    )


def test_handoff_reason_reads_only_known_words():
    assert handoff_reason(ToolCall("c1", "hand_off", {"reason": "not_understood"})) == "not_understood"
    assert handoff_reason(ToolCall("c1", "hand_off", {"reason": "bored"})) == "unknown"
    assert handoff_reason(ToolCall("c1", "hand_off", {})) == "unknown"


def test_tools_for_steps():
    # Behaviour: the AI is offered only the tools its step allows.
    assert [tool.name for tool in tools_for(ALLOWED_TOOLS["collect"])] == ["save_booking_details", "hand_off"]
    assert [tool.name for tool in tools_for(ALLOWED_TOOLS["price"])] == ["hand_off"]


def test_tool_not_allowed_for_step_is_an_error(sign_up_owner):
    # Behaviour: a tool the step does not offer is a wrong call, and nothing is saved.
    owner, business_id, _ = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    outcome = run(business_id, chat, "save_booking_details", allowed=ALLOWED_TOOLS["price"], name="Asha")
    assert outcome.step.is_error
    assert json.loads(outcome.step.result) == {"error": "tool not allowed now"}
    assert outcome.missing is None
    with Session(get_engine()) as session:
        assert session.get(Conversation, chat).name is None


def test_save_booking_details_tool_saves_and_reports_missing(sign_up_owner):
    # Behaviour: the save tool stores the details and tells the model AND the code what is missing.
    owner, business_id, _ = make_shop(sign_up_owner)
    outcome = run(business_id, new_chat(business_id), "save_booking_details", name="Asha", phone="98765 43210")
    assert not outcome.step.is_error
    assert json.loads(outcome.step.result) == {
        "saved": ["name", "phone"],
        "errors": {},
        "missing": ["address", "problem", "service_id"],
    }
    assert outcome.missing == ["address", "problem", "service_id"]


def test_field_error_is_not_a_tool_error(sign_up_owner):
    # Behaviour: a bad phone is a normal result the model must read and act on (ask again).
    owner, business_id, _ = make_shop(sign_up_owner)
    step = call(business_id, new_chat(business_id), "save_booking_details", phone="12345")
    assert not step.is_error
    assert "phone" in json.loads(step.result)["errors"]


def test_unknown_tool_returns_error(sign_up_owner):
    owner, business_id, _ = make_shop(sign_up_owner)
    step = call(business_id, new_chat(business_id), "book_now")
    assert step.is_error
    assert json.loads(step.result) == {"error": "unknown tool"}


@pytest.mark.parametrize("arguments", [{"phone": 98765}, {"email": "a@b.c"}])
def test_bad_arguments_return_error(sign_up_owner, arguments):
    # Behaviour: wrong types or unknown keys are refused whole, and nothing is saved.
    owner, business_id, _ = make_shop(sign_up_owner)
    step = call(business_id, new_chat(business_id), "save_booking_details", **arguments)
    assert step.is_error
    assert json.loads(step.result) == {"error": "bad arguments"}


def test_tool_call_leaves_no_pii_in_logs_or_spans(sign_up_owner, spans, caplog):
    # Behaviour: a phone and an address in a tool call reach neither the logs nor Tempo (AD-13, R15).
    owner, business_id, _ = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    spans.clear()
    with caplog.at_level(logging.DEBUG):
        call(business_id, chat, "save_booking_details", phone="98765 43210", address="Flat 4, MG Road")
    logged = caplog.text + " ".join(str(record.__dict__) for record in caplog.records)
    traced = " ".join(str(dict(span.attributes)) + str(span.events) for span in spans.finished())
    # The whole phone, as typed and as stored: "98765" alone also matches a random thread id.
    for secret in ("98765 43210", "9876543210", "MG Road"):
        assert secret not in logged
        assert secret not in traced
    assert any(getattr(record, "tool", None) == "save_booking_details" for record in caplog.records)


def test_hand_off_is_not_run_as_a_tool(sign_up_owner):
    # Behaviour: the turn ends the chat's AI part on hand_off itself; run_tool never runs it.
    owner, business_id, _ = make_shop(sign_up_owner)
    step = call(business_id, new_chat(business_id), "hand_off")
    assert step.is_error
    assert json.loads(step.result) == {"error": "unknown tool"}


def test_start_new_booking_not_allowed_at_collect(chat):
    # Behaviour (issue #125): the tool runs only when the flow offers it (a closed Booking).
    chat.send("Hi")
    save_all_details(chat)
    outcome = run(chat.business_id, chat.conversation_id, "start_new_booking")
    assert outcome.step.is_error and json.loads(outcome.step.result) == {"error": "tool not allowed now"}
    assert not outcome.new_round
    with Session(get_engine()) as session:
        assert session.get_one(Conversation, chat.conversation_id).problem == "Fan noise"
