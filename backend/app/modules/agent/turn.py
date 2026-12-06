# One Agent turn with tools (story 6.4, AR-4, AR-12, NFR-7).
#
# A "turn" = everything the Agent does to answer the Customer's newest Messages. With tools,
# that can be several AI calls:
#   AI call 1 -> "call list_services"      -> we run it (tools.run_tool)
#   AI call 2 -> "call save_booking_details" -> we run it
#   AI call 3 -> text                       -> the turn ends with that reply
# Each AI call sends the whole conversation again PLUS every tool step so far (for OpenAI: an
# assistant message with tool_calls, then a {"role": "tool"} message with the result).
#
# Limits, so a turn always ends on time and on budget:
# - MAX_TOOL_CALLS: after 4 tool calls, the next AI call has tools OFF, so it must answer with
#   text. So a turn makes at most 5 AI calls, and each one counts against the daily cap and the monthly wallet.
# - FINAL_RESERVE_SECONDS: when less time than this is left, tools go OFF too: the last call
#   needs time to write the answer.
# - A database error in a tool (e.g. a lock wait over 2 s) ends the turn: FR-22 fallback.
import time
import uuid
from dataclasses import dataclass

from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import NotFound
from app.modules.agent.ai import AIModel, ToolStep, Turn
from app.modules.agent.metered import NoAIReply, metered_reply
from app.modules.agent.prompts import REPLY_PROMPT
from app.modules.agent.tools import TOOLS, TurnState, run_tool

# Read at call time, so tests can change them.
MAX_TOOL_CALLS = 4
FINAL_RESERVE_SECONDS = 3.0


@dataclass(frozen=True)
class TurnResult:
    """The turn's answer. text: never blank. actions: chips for the reply."""

    text: str
    actions: list[dict[str, str]]


def run_turn(
    ai: AIModel,
    business_id: uuid.UUID,
    conversation_id: uuid.UUID,
    system: str,
    turns: list[Turn],
    turn_deadline: float,
) -> TurnResult:
    """Call the AI, run the tools it asks for, until it answers with text.

    The caller is inside the chat's tenant_scope, with NO transaction open (AR-4): each tool
    call opens its own short one. Raises NoAIReply (with a fallback reason) when there is no
    answer, like metered_reply."""
    steps: list[ToolStep] = []
    state = TurnState()
    while True:
        may_call_tools = len(steps) < MAX_TOOL_CALLS and turn_deadline - time.monotonic() > FINAL_RESERVE_SECONDS
        ai_reply = metered_reply(
            ai,
            business_id,
            REPLY_PROMPT.version,
            system,
            turns,
            turn_deadline,
            tools=TOOLS,
            steps=steps,
            may_call_tools=may_call_tools,
        )
        if ai_reply.tool_call is None:
            # Never blank: metered_reply raises for a reply with no text and no tool call.
            return TurnResult(ai_reply.text.strip(), state.actions)
        if not may_call_tools:
            # The adapters refuse this too. Checked here as well, so the limits never depend on
            # every adapter getting it right.
            raise NoAIReply("ai_failed")
        try:
            steps.append(run_tool(conversation_id, ai_reply.tool_call, state))
        except SQLAlchemyError, NotFound:
            # The tool's transaction already rolled back. NotFound: the chat was deleted mid-turn.
            # No details: they could hold data (AD-13).
            raise NoAIReply("tool_failed") from None
