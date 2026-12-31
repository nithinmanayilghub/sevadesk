# The OpenAI adapter (AD-11): the public demo's AI (decision 2026-12-04). A paid API that does not
# train on our data, so, like Claude, it has no APP_ENV gate. The call itself is shared with Groq
# (chat_completions.py). The file is not named openai.py, so it never hides the openai package.
from collections.abc import Sequence

import openai

from app.core.settings import get_settings
from app.modules.agent.adapters.chat_completions import chat_completion_reply
from app.modules.agent.ai import AI_MAX_TOKENS, AIConfigError, AIReply, ToolSpec, ToolStep, Turn, temperature_for

# No thinking for a 1-3 sentence chat reply: the reply must fit the 15 s turn (AR-12), and
# thinking tokens are billed.
REASONING_EFFORT = "none"


class OpenAIAI:
    def __init__(self, model_id: str, client: openai.OpenAI | None = None):
        settings = get_settings()
        self.model_id = model_id
        self.max_output_tokens = AI_MAX_TOKENS["openai"]
        self.temperature = temperature_for(model_id)
        api_key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else None
        if client is None and not api_key:  # missing or blank: say so now, not at the first call
            raise AIConfigError("Set OPENAI_API_KEY for AI_PROVIDER=openai.")
        # No auto-retry (AR-12). The time limit is set per call, in reply().
        self.client = client or openai.OpenAI(api_key=api_key, max_retries=0)

    def reply(
        self,
        system: str,
        turns: list[Turn],
        timeout_seconds: float,
        tools: Sequence[ToolSpec] = (),
        steps: Sequence[ToolStep] = (),
        may_call_tools: bool = True,
    ) -> AIReply:
        # gpt-6-luna accepts tools on chat completions only with reasoning_effort "none" (story 6.4).
        return chat_completion_reply(
            self.client,
            self.model_id,
            system,
            turns,
            timeout_seconds,
            self.max_output_tokens,
            reasoning_effort=REASONING_EFFORT,
            temperature=self.temperature,
            tools=tools,
            steps=steps,
            may_call_tools=may_call_tools,
        )
