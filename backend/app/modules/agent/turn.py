# One Agent turn: act, then speak (stories 6.4, 6.11, AR-4, AR-12, NFR-7).
#
# A "turn" = everything the Agent does to answer the Customer's newest Messages:
#   AI call 1 (act)   -> tools for this step only. Text? The turn ends with that reply (1 call).
#                        A tool call? Code runs it (tools.run_tool).
#   AI call 2 (speak) -> tools OFF. It sees the tool's REAL result and the new step, and writes
#                        the reply. So the reply can never claim a save that failed.
# At most 1 tool call and 2 AI calls today; Story 6.7 adds one rewrite call (3 in all, AR-12).
# Each AI call counts against the daily cap and the monthly wallet (metered_reply).
#
# Code, not the AI, decides the step, the tools, and the chips: the turn asks the BookingFlow
# (flow.py) and never works them out itself.
# Code also makes and accepts the Price quote (quotes.settle_quote, Story 6.5): before call 1, and
# after a save that completed the details. The AI never sees the Price and cannot accept it.
# Code also makes the Booking Request on a tapped Slot chip (requests.settle_request, Story 6.6),
# before call 1. A time taken just before the tap gets fixed copy and fresh chips, with no AI call.
# hand_off ends the turn at once: a person takes the chat, with the Handoff copy. So does a tap on
# "Talk to the team" (Story 6.6).
#
# Limits, so a turn always ends on time and on budget:
# - FINAL_RESERVE_SECONDS: when less time than this is left, call 1 has tools OFF: there would be
#   no time left for the speak call.
# - Every write is a code action (actions.run_action). A database error there (e.g. a lock wait
#   over 2 s) ends the turn with the FR-22 fallback; a take-over mid-turn ends it with no reply.
import time
import uuid
from dataclasses import dataclass

from app.modules.agent.ai import AIModel, AIReply, ToolStep
from app.modules.agent.context import TurnFacts, system_prompt
from app.modules.agent.flow import BookingFlow, Step
from app.modules.agent.metered import NoAIReply, metered_reply
from app.modules.agent.pricing import cost_micro_usd
from app.modules.agent.prompts import REPLY_PROMPT
from app.modules.agent.quotes import settle_quote
from app.modules.agent.requests import NO_OTHER_SLOT_TEXT, SLOT_TAKEN_TEXT, settle_request
from app.modules.agent.tools import TOOLS, run_tool, tools_for
from app.modules.inbox.schemas import ActionChip, ChatAction

# Read at call time, so tests can change it.
FINAL_RESERVE_SECONDS = 3.0


@dataclass(frozen=True)
class TurnResult:
    """The turn's answer. text: never blank. actions: chips for the reply."""

    text: str
    actions: list[ChatAction]


@dataclass
class TurnRecord:
    """What the turn did, for the "agent turn finished" log line. Names and numbers only, never
    text (AD-13). run_turn fills it as it goes, so it is right even when the turn raises."""

    step_before: Step
    step_after: Step
    tool: str | None = None
    ai_calls: int = 0  # AI calls that answered (a failed call has its own "ai call finished" line)
    cost_micro_usd: int = 0  # their cost together


def run_turn(
    ai: AIModel,
    business_id: uuid.UUID,
    conversation_id: uuid.UUID,
    facts: TurnFacts,
    turn_deadline: float,
    record: TurnRecord,
) -> TurnResult:
    """Act, then speak. The caller is inside the chat's tenant_scope, with NO transaction open
    (AR-4): the tool call opens its own short one. Raises NoAIReply (with a reason) when there is
    no reply, like metered_reply; hand_off raises NoAIReply("hand_off"), and so does a code action
    after a person took the chat."""
    # Code acts on the Price quote first (Story 6.5): a tapped Accept, or a new quote at price.
    # So call 1 already sees the step that follows (price -> slot after an accept).
    flow = settle_quote(conversation_id, facts.flow, facts.tapped_chip)
    record.step_after = flow.step
    # "Talk to the team" (Story 6.6): the Customer asked for a person. Same ending as the hand_off tool.
    tapped = facts.tapped_chip
    if isinstance(tapped, ActionChip) and tapped.action == "talk_to_team":
        raise NoAIReply("hand_off")
    # Then the Booking Request on a tapped Slot chip (Story 6.6): slot -> sent.
    flow = settle_request(conversation_id, flow, tapped)
    record.step_after = flow.step
    if flow.slot_taken:
        # The tapped time was just taken. Fixed copy and fresh chips: no AI call, nothing to word.
        return TurnResult(SLOT_TAKEN_TEXT if flow.slot_times else NO_OTHER_SLOT_TEXT, flow.chips())
    tools = tools_for(flow.allowed_tools)

    def call(current: BookingFlow, steps: list[ToolStep], may_call_tools: bool) -> AIReply:
        ai_reply = metered_reply(
            ai,
            business_id,
            REPLY_PROMPT.version,
            system_prompt(facts, current),
            facts.turns,
            turn_deadline,
            tools=tools,
            steps=steps,
            may_call_tools=may_call_tools,
        )
        record.ai_calls += 1
        record.cost_micro_usd += cost_micro_usd(ai.model_id, ai_reply.input_tokens, ai_reply.output_tokens)
        return ai_reply

    # AI call 1: act.
    may_call_tools = turn_deadline - time.monotonic() > FINAL_RESERVE_SECONDS
    acted = call(flow, [], may_call_tools)
    if acted.tool_call is None:
        # Never blank: metered_reply raises for a reply with no text and no tool call.
        return TurnResult(acted.text.strip(), flow.chips())
    if not may_call_tools:
        # The adapters refuse this too. Checked here as well, so the limit never depends on every
        # adapter getting it right.
        raise NoAIReply("ai_failed")
    known = {tool.name for tool in TOOLS}
    record.tool = acted.tool_call.name if acted.tool_call.name in known else "unknown"
    if acted.tool_call.name == "hand_off":
        raise NoAIReply("hand_off")  # inbox sends the Handoff copy; a person takes the chat
    # A person who took the chat during this turn ends it here (NoAIReply "hand_off"): no speak
    # call, since its reply would be dropped and it costs money.
    outcome = run_tool(conversation_id, acted.tool_call, flow.allowed_tools)

    # The flow again, from the save's real result (nothing saved: the flow stays as it was). A save
    # that completed the details reaches price: code makes the quote now, so this reply has the chips.
    flow = settle_quote(conversation_id, flow.after_save(outcome.missing), None)
    record.step_after = flow.step

    # AI call 2: speak, tools off.
    spoken = call(flow, [outcome.step], False)
    if spoken.tool_call is not None:
        raise NoAIReply("ai_failed")  # a second tool call: never run (at most 1 per turn)
    return TurnResult(spoken.text.strip(), flow.chips())
