# One Agent turn: act, then speak (stories 6.4, 6.11, AR-4, AR-12, NFR-7).
#
# A "turn" = everything the Agent does to answer the Customer's newest Messages:
#   AI call 1 (act)   -> tools for this step only. Text? The turn ends with that reply (1 call).
#                        A tool call? Code runs it (tools.run_tool).
#   AI call 2 (speak) -> tools OFF. It sees the tool's REAL result and the new step, and writes
#                        the reply. So the reply can never claim a save that failed.
#   Post-check        -> code checks the reply text (guardrails.check_reply, Story 6.7, AD-8): no
#                        money, time, or date, and no Devanagari for a Customer who never wrote it.
#                        A failed draft gets ONE rewrite call: tools off, the same tool result
#                        (the tool is NOT run again), plus the rewrite note for that rule. A
#                        rewrite that fails too ends the turn: guardrail, a person takes over.
# At most 1 tool call and 3 AI calls (act, speak, rewrite; AR-12). Usually 1 or 2.
# Each AI call counts against the daily cap and the monthly wallet (metered_reply).
#
# Code, not the AI, decides the step, the tools, and the chips: the turn asks the BookingFlow
# (flow.py) and never works them out itself.
# Code also runs every code action on the tapped chip (settle.settle_tap): "Talk to the team", the
# Price quote (Story 6.5), and the Booking Request (Story 6.6), in one fixed order, before call 1
# and again after a save. The AI never sees the Price or a time, and cannot accept or book.
# A time taken just before the tap gets fixed copy and fresh chips, with no AI call.
# hand_off ends the turn at once: a person takes the chat, with the Handoff copy. One exception: a
# price question. Code refuses it, the AI writes an offer, and the reply gets a "Talk to the team" button.
#
# Limits, so a turn always ends on time and on budget:
# - FINAL_RESERVE_SECONDS: when less time than this is left, call 1 has tools OFF: there would be
#   no time left for the speak call.
# - A turn with only a tapped Accept or time: tools OFF too (context.only_tapped). Code did the work.
# - Every write is a code action (actions.run_action). A database error there (e.g. a lock wait
#   over 2 s) ends the turn with the FR-22 fallback; a take-over mid-turn ends it with no reply.
import time
import uuid
from dataclasses import dataclass

from app.core.text import has_devanagari
from app.modules.agent.ai import AIModel, AIReply, ToolStep
from app.modules.agent.context import TurnFacts, only_tapped, system_prompt
from app.modules.agent.flow import BookingFlow, Step
from app.modules.agent.guardrails import check_reply, other_script
from app.modules.agent.metered import NoAIReply, metered_reply
from app.modules.agent.pricing import cost_micro_usd
from app.modules.agent.prompts import REPLY_PROMPT, REWRITE_PROMPT, REWRITE_SCRIPT_PROMPT, Prompt
from app.modules.agent.settle import settle_tap
from app.modules.agent.tools import PRICE_QUESTION, TOOLS, handoff_reason, refuse_price_hand_off, run_tool, tools_for
from app.modules.inbox.schemas import ChatAction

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
    handoff_reason: str | None = None  # why the chat went to a person (Story 6.7), else None
    post_check: str | None = None  # the rule the first draft broke (guardrails.check_reply), else None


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
    # A Message in a script the Agent cannot read (Tamil, Arabic, ...): a person takes over at once,
    # with no AI call (FR-19). The Handoff copy is the short English reply.
    newest = facts.turns[-1] if facts.turns else None
    if newest is not None and newest.role == "customer" and other_script(newest.text):
        raise NoAIReply("hand_off", why="other_language")
    # Code acts on the tapped chip first (settle.py): hand off, the Price quote, the Booking Request,
    # in that one order. So call 1 already sees the step that follows (price -> slot -> sent).
    settled = settle_tap(conversation_id, facts.flow, facts.tapped_chip)
    flow = settled.flow
    record.step_after = flow.step
    if settled.fixed_text is not None:
        # Code knows the whole reply (the tapped time was just taken): no AI call, nothing to word.
        return TurnResult(settled.fixed_text, flow.chips())
    tools = tools_for(flow.allowed_tools)
    # Devanagari is allowed only for a Customer who wrote it at least once. The whole history, not
    # the newest Message: a Hindi Customer's chip tap ("No", "Other times") is in English letters.
    devanagari_ok = any(turn.role == "customer" and has_devanagari(turn.text) for turn in facts.turns)

    def call(
        current: BookingFlow, steps: list[ToolStep], may_call_tools: bool, rewrite: Prompt | None = None
    ) -> AIReply:
        system = system_prompt(facts, current)
        if rewrite is not None:  # the post-check failed: the same prompt, plus the rewrite note
            system += "\n\n" + rewrite.template
        ai_reply = metered_reply(
            ai,
            business_id,
            (rewrite or REPLY_PROMPT).version,
            system,
            facts.turns,
            turn_deadline,
            tools=tools,
            steps=steps,
            may_call_tools=may_call_tools,
        )
        record.ai_calls += 1
        record.cost_micro_usd += cost_micro_usd(ai.model_id, ai_reply.input_tokens, ai_reply.output_tokens)
        return ai_reply

    def finish(current: BookingFlow, steps: list[ToolStep], text: str, offer_team: bool = False) -> TurnResult:
        """The post-check (AD-8), on every AI-written reply. A failed draft gets ONE rewrite: tools
        off, the same steps (the tool's real result; the tool is NOT run again). Never logs text."""
        names = tuple(service.name for service in current.services)  # the Business's own words: allowed
        failure = check_reply(text, names, devanagari_ok)
        if failure is None:
            return TurnResult(text.strip(), current.chips(offer_team))
        record.post_check = failure
        note = REWRITE_SCRIPT_PROMPT if failure == "script" else REWRITE_PROMPT
        again = call(current, steps, False, rewrite=note)
        if again.tool_call is not None:
            raise NoAIReply("ai_failed")  # tools are off for the rewrite
        if check_reply(again.text, names, devanagari_ok) is not None:
            raise NoAIReply("guardrail")  # failed twice: a person takes over, with the Handoff copy
        return TurnResult(again.text.strip(), current.chips(offer_team))

    # AI call 1: act. No tools after a tap alone: the Customer asked for nothing else.
    enough_time = turn_deadline - time.monotonic() > FINAL_RESERVE_SECONDS
    may_call_tools = enough_time and not only_tapped(facts.turns)
    acted = call(flow, [], may_call_tools)
    if acted.tool_call is None:
        # Never blank: metered_reply raises for a reply with no text and no tool call.
        return finish(flow, [], acted.text)
    if not may_call_tools:
        # The adapters refuse this too. Checked here as well, so the limit never depends on every
        # adapter getting it right.
        raise NoAIReply("ai_failed")
    known = {tool.name for tool in TOOLS}
    record.tool = acted.tool_call.name if acted.tool_call.name in known else "unknown"
    if acted.tool_call.name == "hand_off":
        why = handoff_reason(acted.tool_call)
        if why != PRICE_QUESTION:
            # inbox sends the Handoff copy; a person takes the chat
            raise NoAIReply("hand_off", why=why)
        # A price question: offer the team first, in words (call 2) and with a button. Nothing was saved.
        offer_step = refuse_price_hand_off(acted.tool_call).step
        offered = call(flow, [offer_step], False)
        if offered.tool_call is not None:
            raise NoAIReply("ai_failed")  # tools are off for this call
        return finish(flow, [offer_step], offered.text, offer_team=True)
    # A person who took the chat during this turn ends it here (NoAIReply "hand_off"): no speak
    # call, since its reply would be dropped and it costs money.
    outcome = run_tool(conversation_id, acted.tool_call, flow.allowed_tools)

    # The flow again, from the tool's real result (nothing saved: the flow stays as it was). A save
    # that completed the details reaches price: code makes the quote now, so this reply has the chips.
    # A new booking round (issue #125) forgets the old Booking and quote: back to collect.
    after = flow.new_round(outcome.missing or []) if outcome.new_round else flow.after_save(outcome.missing)
    flow = settle_tap(conversation_id, after, None).flow
    record.step_after = flow.step

    # AI call 2: speak, tools off.
    spoken = call(flow, [outcome.step], False)
    if spoken.tool_call is not None:
        raise NoAIReply("ai_failed")  # a second tool call: never run (at most 1 per turn)
    return finish(flow, [outcome.step], spoken.text)
