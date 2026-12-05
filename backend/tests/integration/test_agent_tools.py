# Integration tests: the Agent's tools (story 6.4). The AI asks for a tool; our code runs it with
# run_tool and sends the result back in the next AI call. Each tool call is its own short
# transaction (AR-4). The fixed clock is Monday (booking_helpers.NOW); Sunday is closed.
import json
import logging
import uuid

import pytest
from tests.integration.booking_helpers import fixed_clock, make_shop
from tests.integration.test_inbox_list import new_chat
from tests.integration.test_tenant_isolation import SERVICE

from app.core.tenancy import tenant_scope
from app.modules.agent.ai import ToolCall
from app.modules.agent.tools import NO_SERVICE_RESULT, SERVICE_SAVED_RESULT, TOOLS, TurnState, run_tool

pytestmark = pytest.mark.usefixtures("fixed_clock")
__all__ = ["fixed_clock"]  # imported so pytest can find the fixture by name


def call(business_id: uuid.UUID, chat: uuid.UUID, tool: str, state: TurnState | None = None, **arguments):
    """One tool call, as the turn runs it: inside the chat's Business."""
    with tenant_scope(business_id):
        return run_tool(chat, ToolCall("c1", tool, arguments), state or TurnState(actions=[]))


def test_four_tools_are_defined():
    names = [tool.name for tool in TOOLS]
    assert names == ["list_services", "get_working_hours", "save_booking_details", "show_service_choices"]


def test_list_services_has_no_price(sign_up_owner):
    # Behaviour: the Agent learns the Services' ids, names, and lengths, never a price (no quotes yet).
    owner, business_id, service_id = make_shop(sign_up_owner)
    step = call(business_id, new_chat(business_id), "list_services")
    assert not step.is_error
    assert json.loads(step.result) == [{"service_id": str(service_id), "name": "Fan repair", "duration_minutes": 60}]
    assert "price" not in step.result


def test_working_hours_say_open_or_closed_only(sign_up_owner):
    # Behaviour: 7 days from today, open or closed only: no times, no dates (R5).
    owner, business_id, _ = make_shop(sign_up_owner)
    step = call(business_id, new_chat(business_id), "get_working_hours")
    days = json.loads(step.result)
    assert [day["weekday"] for day in days] == ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    assert {"weekday": "Sun", "open": False} in days
    assert {"weekday": "Mon", "open": True} in days
    assert ":" not in step.result.replace('": ', "").replace('":', "")  # no "10:00"


def test_save_booking_details_tool_saves_and_reports_missing(sign_up_owner):
    # Behaviour: the save tool stores the details and tells the model what is still missing.
    owner, business_id, _ = make_shop(sign_up_owner)
    step = call(business_id, new_chat(business_id), "save_booking_details", name="Asha", phone="98765 43210")
    assert not step.is_error
    assert json.loads(step.result) == {
        "saved": ["name", "phone"],
        "errors": {},
        "missing": ["address", "problem", "service_id"],
    }


def test_field_error_is_not_a_tool_error(sign_up_owner):
    # Behaviour: a bad phone is a normal result the model must read and act on (ask again).
    owner, business_id, _ = make_shop(sign_up_owner)
    step = call(business_id, new_chat(business_id), "save_booking_details", phone="12345")
    assert not step.is_error
    assert "phone" in json.loads(step.result)["errors"]


def test_show_service_choices_builds_chips_for_active_services(sign_up_owner):
    # Behaviour: the reply gets one button ("chip") per ACTIVE Service.
    owner, business_id, service_id = make_shop(sign_up_owner)
    off = owner.post("/api/v1/services", json=SERVICE | {"name": "Old job", "is_active": False})
    assert off.status_code == 201
    state = TurnState(actions=[])
    step = call(business_id, new_chat(business_id), "show_service_choices", state)
    assert step.result == "The Service buttons will show under your reply."
    assert state.actions == [{"type": "service", "service_id": str(service_id), "label": "Fan repair"}]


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
    for secret in ("98765", "MG Road"):
        assert secret not in logged
        assert secret not in traced
    assert any(getattr(record, "tool", None) == "save_booking_details" for record in caplog.records)


def test_no_chips_once_the_service_is_saved(sign_up_owner):
    # Behaviour: the chips belong to the question "which Service?". Once the Service is saved,
    # show_service_choices adds no chips, and says why (smoke test, story 6.4).
    owner, business_id, service_id = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    call(business_id, chat, "save_booking_details", service_id=str(service_id))
    state = TurnState(actions=[])
    step = call(business_id, chat, "show_service_choices", state)
    assert not step.is_error
    assert step.result == SERVICE_SAVED_RESULT
    assert state.actions == []


def test_saving_the_service_removes_chips_from_this_turn(sign_up_owner):
    # Behaviour: chips first, then the Service is saved in the same turn: no chips go out.
    owner, business_id, service_id = make_shop(sign_up_owner)
    chat = new_chat(business_id)
    state = TurnState(actions=[])
    call(business_id, chat, "show_service_choices", state)
    assert state.actions  # the chips were added
    call(business_id, chat, "save_booking_details", state, service_id=str(service_id))
    assert state.actions == []


def test_no_chips_when_the_business_has_no_active_services(sign_up_owner):
    # Behaviour: with no active Service, the tool says so, and adds no chips.
    owner, business_id, service_id = make_shop(sign_up_owner)
    owner.put(f"/api/v1/services/{service_id}", json=SERVICE | {"is_active": False})
    state = TurnState(actions=[])
    step = call(business_id, new_chat(business_id), "show_service_choices", state)
    assert step.result == NO_SERVICE_RESULT
    assert state.actions == []
