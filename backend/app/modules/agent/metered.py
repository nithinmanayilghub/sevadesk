# One metered AI call (AD-12, AR-12, NFR-7): the ONLY way the Agent calls the AI.
#
# metered_reply wraps one ai.reply in the cost and time rules, in this order:
#   1. Enough time left in the turn? With less than MIN_AI_SECONDS, skip: the call could not
#      finish, and it costs money. Checked BEFORE the cap, so a skipped call uses no slot.
#   2. The daily cap (cap.py): count this call BEFORE making it. Redis down = do not call
#      (fail closed: we cannot count, so we do not spend).
#   3. The monthly wallet (cap.py, story 6.10): hold back the most this call can cost. Over the
#      budget = do not call (monthly_budget). After the daily cap, so a daily refusal never has
#      to give a reserve back.
#   4. Time left again: talking to Redis can take up to 2 s. A skip here gives the reserve back.
#   5. The call itself, traced (llm_trace.py), with only the time left in the turn.
#   6. Settle: correct the wallet with the real cost from the token counts.
# A caller gets the reply, or NoAIReply with a fallback reason. So a caller that makes several
# AI calls in one turn (a tool loop) gets all the rules on every call, without copying them.
import json
import logging
import time
import uuid
from collections.abc import Sequence
from typing import Literal

import redis

from app.modules.agent import cap
from app.modules.agent.ai import AIFailed, AIModel, AIReply, ToolSpec, ToolStep, Turn
from app.modules.agent.llm_trace import traced_reply
from app.modules.agent.pricing import cost_micro_usd

logger = logging.getLogger(__name__)

# With less time left than this, the AI call is skipped. Read at call time, so tests can change it.
MIN_AI_SECONDS = 1.0
# Room for what the provider adds around our text (role names, message and tool framing).
MESSAGE_OVERHEAD_TOKENS = 1_000

# Why there is no reply. inbox turns each one into the FR-22 copy or the Handoff copy
# (inbox.agent_chat.HANDOFF_COPY_REASONS). chat_limit is decided in reply.py, once per turn.
# guardrail: a draft and its one rewrite both failed the post-check (turn.py, Story 6.7).
NoReplyReason = Literal[
    "deadline",
    "daily_cap",
    "monthly_budget",
    "chat_limit",
    "cap_unavailable",
    "ai_failed",
    "tool_failed",
    "hand_off",
    "guardrail",
]


class NoAIReply(Exception):
    """The Agent got no AI reply this turn. reason is a short word, never provider text (AD-13).
    why: for reason "hand_off" only, why the chat goes to a person: one of tools.HANDOFF_REASONS
    (the AI asked), asked_for_person (the chip), chat_taken (a person took the chat), or
    open_request_limit (an anti-hoarding limit refused the request). reply.py logs it (Story 6.7)."""

    def __init__(self, reason: NoReplyReason, why: str | None = None):
        super().__init__(reason)
        self.reason: NoReplyReason = reason
        self.why = why


def worst_input_tokens(system: str, turns: Sequence[Turn], steps: Sequence[ToolStep], tools: Sequence[ToolSpec]) -> int:
    """The most input tokens this call can use: the UTF-8 BYTES of everything we send, plus room
    for the provider's framing. A token is never smaller than one byte, so bytes >= tokens. It
    over-counts (English is about 4 bytes per token); settle gives the extra back."""
    sent = [
        system,
        [turn.text for turn in turns],
        [[step.call.name, step.call.arguments, step.result] for step in steps],
        [[tool.name, tool.description, tool.parameters] for tool in tools],
    ]
    return len(json.dumps(sent, ensure_ascii=False).encode()) + MESSAGE_OVERHEAD_TOKENS


def metered_reply(
    ai: AIModel,
    business_id: uuid.UUID,
    prompt_version: str,
    system: str,
    turns: list[Turn],
    turn_deadline: float,
    langfuse=None,  # a Langfuse client; only llm_trace.py imports langfuse (a test checks)
    *,
    tools: Sequence[ToolSpec] = (),
    steps: Sequence[ToolStep] = (),
    may_call_tools: bool = True,
) -> AIReply:
    """One AI call inside the turn (turn_deadline is a time.monotonic() value), counted against
    the Business's daily cap and the monthly wallet, and traced. Raises NoAIReply when there is
    no reply.
    langfuse: tests pass an in-memory one; None = the process's client.
    tools, steps, may_call_tools: passed to the AI as they are (story 6.4; see ai.AIModel). Each
    round of a tool loop is one call here, so each one counts against the cap (NFR-7)."""
    if turn_deadline - time.monotonic() < MIN_AI_SECONDS:
        raise NoAIReply("deadline")
    # The worst case: every input byte a token, and the adapter's full output limit.
    reserve = cost_micro_usd(ai.model_id, worst_input_tokens(system, turns, steps, tools), ai.max_output_tokens)
    # Read ONCE: settle must go into the month the reserve came from (a call at midnight UTC).
    month = cap.utc_month()
    try:
        if not cap.take_ai_call(business_id):
            raise NoAIReply("daily_cap")
        if not cap.reserve_spend(reserve, month):
            raise NoAIReply("monthly_budget")
    except redis.exceptions.RedisError:
        raise NoAIReply("cap_unavailable") from None
    time_left = turn_deadline - time.monotonic()
    if time_left < MIN_AI_SECONDS:
        _settle(ai, reserve, month, 0, 0)  # no call: the whole reserve comes back
        raise NoAIReply("deadline")
    # Settle runs only after a KNOWN outcome: a reply, or an AIFailed with its billed tokens. A
    # timeout (bill_unknown) or any other error leaves the reserve counted: we do not know the bill,
    # so we count the most.
    try:
        # traced_reply raises AIFailed for blank text too, so a returned reply has text or a tool call.
        reply = traced_reply(
            ai,
            prompt_version,
            system,
            turns,
            time_left,
            langfuse,
            tools=tools,
            steps=steps,
            may_call_tools=may_call_tools,
        )
    except AIFailed as error:
        if not error.bill_unknown:  # a timeout may still be billed: keep the whole reserve
            _settle(ai, reserve, month, error.input_tokens, error.output_tokens)
        # The error's short reason only: a provider's text could quote the Customer (AD-13).
        logger.warning("agent reply failed", extra={"error": str(error)})
        raise NoAIReply("ai_failed") from None
    _settle(ai, reserve, month, reply.input_tokens, reply.output_tokens)
    return reply


def _settle(ai: AIModel, reserve: int, month: str, input_tokens: int, output_tokens: int) -> None:
    """Correct the wallet: add (real cost - reserve). A Redis error here never stops the reply:
    the reserve stays counted, which is usually MORE than the real cost (safe)."""
    try:
        cap.settle_spend(cost_micro_usd(ai.model_id, input_tokens, output_tokens) - reserve, month)
    except redis.exceptions.RedisError:
        logger.warning("agent budget settle failed")
