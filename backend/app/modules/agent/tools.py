# The Agent's tools (stories 6.4, 6.11, FR-16, AR-13). A "tool" is a function the AI may ASK us to
# run. The AI never runs code: it answers with a tool call (a name + arguments). run_tool runs it
# here, and the turn (turn.py) sends the result back to the AI in the next call.
#
# Three tools, defined ONCE here (TOOLS). Each adapter turns them into its provider's format;
# for OpenAI that is {"type": "function", "function": {name, description, parameters}}.
#   save_booking_details  -> inbox stores the details; the result says what is still missing.
#   start_new_booking     -> a new job in the same chat (issue #125): inbox clears the job details
#                            and starts a new booking round. Offered only after a closed Booking.
#   hand_off              -> a person takes the chat. The turn handles it (no transaction here).
#                            It must give a reason (HANDOFF_REASONS, Story 6.7), for the turn log.
# Facts (Services, open days) are no longer tools: code reads them first (agent/context.py).
# Chips are no longer a tool: code builds them (agent/flow.py).
#
# Rules:
# - Only the tools the chat's step allows (BookingFlow.allowed_tools) are offered, and run_tool refuses
#   any other: the AI cannot be talked into a tool its step does not allow.
# - Each save is a code action (actions.run_action): one short transaction (AR-4), a 2 s lock
#   limit, and a failure (a person took the chat, a database error) raises NoAIReply to the turn.
# - Logs and spans get the tool's NAME and outcome only, never arguments or results (AD-13).
import json
import logging
import uuid
from dataclasses import dataclass

from pydantic import ValidationError

from app.modules.agent.actions import run_action
from app.modules.agent.ai import ToolCall, ToolSpec, ToolStep
from app.modules.inbox import agent_chat
from app.modules.inbox.schemas import BookingDetailsIn

logger = logging.getLogger(__name__)

_DETAIL = {"type": "string"}

# Why the AI hands off (Story 6.7, FR-19, FR-21). Logged on the "agent turn finished" line only:
# no table (architecture D7). The Customer sees the same Handoff copy for each.
#
# price_question is the one reason code REFUSES (refuse_price_hand_off): the AI kept sending "can I get
# a discount?" straight to the team, whatever the prompt said. It has its own word so that code can tell.
PRICE_QUESTION = "price_question"
HANDOFF_REASONS = ("asked_for_person", PRICE_QUESTION, "out_of_scope", "not_understood", "other_language")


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
        name="start_new_booking",
        description=(
            "Start a new booking in this chat when the Customer asks for another job after the last "
            "booking was closed (confirmed, declined, expired, completed or cancelled). Their name, "
            "phone and address stay saved."
        ),
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
    ),
    ToolSpec(
        name="hand_off",
        description="Hand the chat to a person from the team, with the reason.",
        parameters={
            "type": "object",
            "properties": {
                "reason": {
                    "type": "string",
                    "enum": list(HANDOFF_REASONS),
                    "description": (
                        "Why: asked_for_person (they asked for a person, or said yes to your offer), "
                        "price_question (a discount, a lower price, or any question about the price), "
                        "out_of_scope (a complaint, a refund, or nothing to do with booking a visit; "
                        "never a price question or a goodbye), not_understood (you failed to understand "
                        "them twice in a row), other_language (not English or Hindi)."
                    ),
                },
            },
            "required": ["reason"],
            "additionalProperties": False,
        },
    ),
)


def handoff_reason(call: ToolCall) -> str:
    """The reason a hand_off call gives, or "unknown" when it is missing or not one of ours. A bad
    reason never blocks the hand-off: a Customer who wants a person must get one (Story 6.7)."""
    reason = call.arguments.get("reason")
    return reason if reason in HANDOFF_REASONS else "unknown"


def refuse_price_hand_off(call: ToolCall) -> ToolOutcome:
    """Code's answer to hand_off for a price question: no person yet, the AI must write the offer. The
    turn adds the "Talk to the team" button to that reply, so the Customer is never stuck."""
    return _error(
        call,
        "Not handed off: the Customer did not ask for a person. Say that the team can answer price questions "
        "and offer to connect them: a button under your reply does it. If the Customer said no or goodbye, "
        "answer warmly in one sentence instead.",
    )


def tools_for(allowed: frozenset[str]) -> tuple[ToolSpec, ...]:
    """The tools the AI is offered (allowed: BookingFlow.allowed_tools), in TOOLS order."""
    return tuple(tool for tool in TOOLS if tool.name in allowed)


@dataclass(frozen=True)
class ToolOutcome:
    """One tool call's result. step: what the AI reads back. missing: the details still missing
    after a save, for the code to work out the new step; None when nothing was saved.
    new_round: True when start_new_booking started a new booking round (issue #125)."""

    step: ToolStep
    missing: list[str] | None = None
    new_round: bool = False


def run_tool(conversation_id: uuid.UUID, call: ToolCall, allowed: frozenset[str]) -> ToolOutcome:
    """Run one tool call in its own transaction. The caller is inside the chat's tenant_scope.
    allowed: the tool names the chat's step allows (BookingFlow.allowed_tools).

    A ToolStep with is_error=True means the CALL was wrong (not allowed now, unknown tool, bad
    arguments). A field error inside save_booking_details is a normal result: the model must read it."""
    if call.name not in _RUNNERS:
        # hand_off is handled by the turn, never run here: anything else is unknown.
        outcome = _error(call, "unknown tool")
    elif call.name not in allowed:
        outcome = _error(call, "tool not allowed now")
    else:
        outcome = _RUNNERS[call.name](conversation_id, call)
    logger.info("agent tool call", extra={"tool": call.name, "outcome": "error" if outcome.step.is_error else "ok"})
    return outcome


def _save_booking_details(conversation_id: uuid.UUID, call: ToolCall) -> ToolOutcome:
    try:
        details = BookingDetailsIn.model_validate(call.arguments)
    except ValidationError:
        return _error(call, "bad arguments")
    # A person took the chat: run_action raises NoAIReply("hand_off"), so the turn ends with no
    # paid speak call and no new step (story 6.11 review).
    status = run_action(lambda session: agent_chat.save_booking_details(session, conversation_id, details))
    return ToolOutcome(ToolStep(call=call, result=status.model_dump_json()), missing=status.missing)


def _start_new_booking(conversation_id: uuid.UUID, call: ToolCall) -> ToolOutcome:
    # No arguments to check: the tool takes none (any sent are ignored).
    status = run_action(lambda session: agent_chat.start_new_booking(session, conversation_id))
    return ToolOutcome(ToolStep(call=call, result=status.model_dump_json()), missing=status.missing, new_round=True)


# The tools run here, by name. hand_off is not one: the turn handles it.
_RUNNERS = {"save_booking_details": _save_booking_details, "start_new_booking": _start_new_booking}


def _error(call: ToolCall, reason: str) -> ToolOutcome:
    return ToolOutcome(ToolStep(call=call, result=json.dumps({"error": reason}), is_error=True))
