# One metered AI call (AD-12, AR-12, NFR-7): the ONLY way the Agent calls the AI.
#
# metered_reply wraps one ai.reply in the three cost and time rules, in this order:
#   1. Enough time left in the turn? With less than MIN_AI_SECONDS, skip: the call could not
#      finish, and it costs money. Checked BEFORE the cap, so a skipped call uses no slot.
#   2. The daily cap (cap.py): count this call BEFORE making it. Redis down = do not call
#      (fail closed: we cannot count, so we do not spend).
#   3. Time left again: talking to Redis can take up to 2 s.
#   4. The call itself, traced (llm_trace.py), with only the time left in the turn.
# A caller gets the reply, or NoAIReply with a fallback reason. So a caller that makes several
# AI calls in one turn (a tool loop) gets all the rules on every call, without copying them.
import logging
import time
import uuid
from collections.abc import Sequence
from typing import Literal

import redis

from app.modules.agent import cap
from app.modules.agent.ai import AIFailed, AIModel, AIReply, ToolSpec, ToolStep, Turn
from app.modules.agent.llm_trace import traced_reply

logger = logging.getLogger(__name__)

# With less time left than this, the AI call is skipped. Read at call time, so tests can change it.
MIN_AI_SECONDS = 1.0

# Why there is no reply. inbox turns each one into the FR-22 copy (or the Handoff copy for daily_cap).
NoReplyReason = Literal["deadline", "daily_cap", "cap_unavailable", "ai_failed", "tool_failed"]


class NoAIReply(Exception):
    """The Agent got no AI reply this turn. reason is a short word, never provider text (AD-13)."""

    def __init__(self, reason: NoReplyReason):
        super().__init__(reason)
        self.reason: NoReplyReason = reason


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
    the Business's daily cap and traced. Raises NoAIReply when there is no reply.
    langfuse: tests pass an in-memory one; None = the process's client.
    tools, steps, may_call_tools: passed to the AI as they are (story 6.4; see ai.AIModel). Each
    round of a tool loop is one call here, so each one counts against the cap (NFR-7)."""
    if turn_deadline - time.monotonic() < MIN_AI_SECONDS:
        raise NoAIReply("deadline")
    try:
        allowed = cap.take_ai_call(business_id)
    except redis.exceptions.RedisError:
        raise NoAIReply("cap_unavailable") from None
    if not allowed:
        raise NoAIReply("daily_cap")
    time_left = turn_deadline - time.monotonic()
    if time_left < MIN_AI_SECONDS:
        raise NoAIReply("deadline")
    try:
        # traced_reply raises AIFailed for blank text too, so a returned reply has text or a tool call.
        return traced_reply(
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
        # The error's short reason only: a provider's text could quote the Customer (AD-13).
        logger.warning("agent reply failed", extra={"error": str(error)})
        raise NoAIReply("ai_failed") from None
