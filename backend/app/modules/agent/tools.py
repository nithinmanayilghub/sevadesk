# The Agent's tools (stories 6.4, 6.11, FR-16, AR-13). A "tool" is a function the AI may ASK us to
# run. The AI never runs code: it answers with a tool call (a name + arguments). run_tool runs it
# here, and the turn (turn.py) sends the result back to the AI in the next call.
#
# Two tools, defined ONCE here (TOOLS). Each adapter turns them into its provider's format;
# for OpenAI that is {"type": "function", "function": {name, description, parameters}}.
#   save_booking_details  -> inbox stores the details; the result says what is still missing.
#   hand_off              -> a person takes the chat. The turn handles it (no transaction here).
# Facts (Services, open days) are no longer tools: code reads them first (agent/context.py).
# Chips are no longer a tool: code builds them (agent/steps.py).
#
# Rules:
# - Only the tools the chat's step allows (steps.ALLOWED_TOOLS) are offered, and run_tool refuses
#   any other: the AI cannot be talked into a tool its step does not allow.
# - One short transaction per tool call (AR-4), with a 2 s limit on waiting for a lock (R4).
#   A database error is NOT caught here: the turn turns it into the FR-22 fallback.
# - Logs and spans get the tool's NAME and outcome only, never arguments or results (AD-13).
import json
import logging
import uuid
from dataclasses import dataclass

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.db import get_engine, set_lock_timeout
from app.modules.agent.ai import ToolCall, ToolSpec, ToolStep
from app.modules.agent.steps import ALLOWED_TOOLS, Step
from app.modules.inbox import service as inbox_service
from app.modules.inbox.schemas import BookingDetailsIn

logger = logging.getLogger(__name__)

NO_ARGUMENTS = {"type": "object", "properties": {}, "additionalProperties": False}
_DETAIL = {"type": "string"}


TOOLS: tuple[ToolSpec, ...] = (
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
                "service_id": _DETAIL | {"description": "The chosen Service's id from the Services list."},
            },
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="hand_off",
        description=(
            "Hand the chat to a person from the team. Use it when the Customer asks for a person, "
            "or asks about something other than booking a visit."
        ),
        parameters=NO_ARGUMENTS,
    ),
)


def tools_for(step: Step) -> tuple[ToolSpec, ...]:
    """The tools the AI is offered at this step, in TOOLS order."""
    return tuple(tool for tool in TOOLS if tool.name in ALLOWED_TOOLS[step])


@dataclass(frozen=True)
class ToolOutcome:
    """One tool call's result. step: what the AI reads back. missing: the details still missing
    after a save, for the code to work out the new step; None when nothing was saved.
    stop: a person has the chat now (inbox STOP_ERROR): the turn ends, with no reply."""

    step: ToolStep
    missing: list[str] | None = None
    stop: bool = False


def run_tool(conversation_id: uuid.UUID, call: ToolCall, allowed: frozenset[str]) -> ToolOutcome:
    """Run one tool call in its own transaction. The caller is inside the chat's tenant_scope.
    allowed: the tool names the chat's step allows (steps.ALLOWED_TOOLS[step]).

    A ToolStep with is_error=True means the CALL was wrong (not allowed now, unknown tool, bad
    arguments). A field error inside save_booking_details is a normal result: the model must read it."""
    if call.name != "save_booking_details":
        # hand_off is handled by the turn, never run here: anything else is unknown.
        outcome = _error(call, "unknown tool")
    elif call.name not in allowed:
        outcome = _error(call, "tool not allowed now")
    else:
        outcome = _save_booking_details(conversation_id, call)
    logger.info("agent tool call", extra={"tool": call.name, "outcome": "error" if outcome.step.is_error else "ok"})
    return outcome


def _save_booking_details(conversation_id: uuid.UUID, call: ToolCall) -> ToolOutcome:
    try:
        details = BookingDetailsIn.model_validate(call.arguments)
    except ValidationError:
        return _error(call, "bad arguments")
    with Session(get_engine()) as session, session.begin():
        # Wait at most 2 s for a row lock, then fail (a database error): the turn has 9 s in all.
        set_lock_timeout(session, 2)
        status = inbox_service.save_booking_details(session, conversation_id, details)
    if "stop" in status.errors:
        # Nothing was saved, and the chat is not ours any more: no new step (story 6.11 review).
        return ToolOutcome(ToolStep(call=call, result=status.model_dump_json()), stop=True)
    return ToolOutcome(ToolStep(call=call, result=status.model_dump_json()), missing=status.missing)


def _error(call: ToolCall, reason: str) -> ToolOutcome:
    return ToolOutcome(ToolStep(call=call, result=json.dumps({"error": reason}), is_error=True))
