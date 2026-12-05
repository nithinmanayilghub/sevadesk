# The Agent's tools (story 6.4, FR-16). A "tool" is a function the AI may ASK us to run. The
# AI never runs code: it answers with a tool call (a name + arguments). run_tool runs it here,
# and the turn (turn.py) sends the result back to the AI in the next call.
#
# Four tools, defined ONCE here (TOOLS). Each adapter turns them into its provider's format;
# for OpenAI that is {"type": "function", "function": {name, description, parameters}}.
#   list_services         -> this Business's active Services: id, name, length. No price.
#   get_working_hours     -> the next 7 days: open or closed. No times, no dates (R5).
#   save_booking_details  -> inbox stores the details; the result says what is still missing.
#   show_service_choices  -> the reply gets one button ("chip") per active Service.
#
# Rules:
# - One short transaction per tool call (AR-4), with a 2 s limit on waiting for a lock (R4).
#   A database error is NOT caught here: the turn turns it into the FR-22 fallback.
# - Logs and spans get the tool's NAME and outcome only, never arguments or results (AD-13).
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import timedelta

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.db import get_engine, set_lock_timeout
from app.modules.agent.ai import ToolCall, ToolSpec, ToolStep
from app.modules.business import service as business_service
from app.modules.inbox import service as inbox_service
from app.modules.inbox.schemas import BookingDetailsIn

logger = logging.getLogger(__name__)

NO_ARGUMENTS = {"type": "object", "properties": {}, "additionalProperties": False}
_DETAIL = {"type": "string"}
CHIPS_RESULT = "The Service buttons will show under your reply."
NO_SERVICE_RESULT = "This Business has no Services to show, so no buttons. Do not mention buttons."
SERVICE_SAVED_RESULT = "The Service is already saved, so no buttons. Do not ask which Service."
# Fixed English names: strftime("%a") would follow the server's language setting.
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="list_services",
        description="List the Services this Business offers now: service_id, name, and minutes.",
        parameters=NO_ARGUMENTS,
    ),
    ToolSpec(
        name="get_working_hours",
        description="For the next 7 days, starting today, say if the Business is open on each weekday.",
        parameters=NO_ARGUMENTS,
    ),
    ToolSpec(
        name="save_booking_details",
        description=(
            "Save booking details as soon as the Customer gives any. Send only the fields they gave. "
            "The result lists what was saved, errors to fix by asking again, and what is still missing."
        ),
        parameters={
            "type": "object",
            "properties": {
                "name": _DETAIL | {"description": "The Customer's name."},
                "phone": _DETAIL | {"description": "The Customer's Indian mobile number."},
                "address": _DETAIL | {"description": "Where the job is."},
                "problem": _DETAIL | {"description": "What is wrong, in the Customer's words."},
                "service_id": _DETAIL | {"description": "The chosen Service's service_id from list_services."},
            },
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="show_service_choices",
        description=(
            "Show the Customer one button per Service under your reply. "
            "Use it only while service_id is still missing, when you ask which Service."
        ),
        parameters=NO_ARGUMENTS,
    ),
)


@dataclass
class TurnState:
    """What the tools add to this turn's reply. actions: the chips to show under it."""

    actions: list[dict[str, str]] = field(default_factory=list)


def run_tool(conversation_id: uuid.UUID, call: ToolCall, state: TurnState) -> ToolStep:
    """Run one tool call in its own transaction. The caller is inside the chat's tenant_scope.

    A ToolStep with is_error=True means the CALL was wrong (unknown tool, bad arguments).
    A field error inside save_booking_details is a normal result: the model must read it."""
    with Session(get_engine()) as session, session.begin():
        # Wait at most 2 s for a row lock, then fail (a database error): the turn has 9 s in all.
        set_lock_timeout(session, 2)
        result, is_error = _dispatch(session, conversation_id, call, state)
    logger.info("agent tool call", extra={"tool": call.name, "outcome": "error" if is_error else "ok"})
    return ToolStep(call=call, result=result, is_error=is_error)


def _dispatch(session: Session, conversation_id: uuid.UUID, call: ToolCall, state: TurnState) -> tuple[str, bool]:
    """(result text for the model, is_error)."""
    if call.name == "list_services":
        services = business_service.list_active_services(session)
        return _json(
            [
                {"service_id": str(s.service_id), "name": s.name, "duration_minutes": s.duration_minutes}
                for s in services
            ]
        ), False
    if call.name == "get_working_hours":
        today = business_service.business_clock(session).today
        days = [today + timedelta(days=offset) for offset in range(7)]
        hours = business_service.open_hours(session, days)
        return _json([{"weekday": _WEEKDAYS[day.weekday()], "open": hours[day] is not None} for day in days]), False
    if call.name == "save_booking_details":
        try:
            details = BookingDetailsIn.model_validate(call.arguments)
        except ValidationError:
            return _json({"error": "bad arguments"}), True
        status = inbox_service.save_booking_details(session, conversation_id, details)
        if "service_id" not in status.missing:
            # The chips ask "which Service?". That is answered now, so none go out this turn.
            state.actions = []
        return status.model_dump_json(), False
    if call.name == "show_service_choices":
        # Chips only while the Service is still missing: the AI does not always follow the prompt.
        if "service_id" not in inbox_service.missing_booking_details(session, conversation_id):
            return SERVICE_SAVED_RESULT, False
        services = business_service.list_active_services(session)
        if not services:
            return NO_SERVICE_RESULT, False
        state.actions = [{"type": "service", "service_id": str(s.service_id), "label": s.name} for s in services]
        return CHIPS_RESULT, False
    return _json({"error": "unknown tool"}), True


def _json(value: object) -> str:
    # ensure_ascii=False: Hindi Service names stay readable (and short) for the model.
    return json.dumps(value, ensure_ascii=False)
