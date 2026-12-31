# The Groq adapter (story 6.1, AD-11): free-tier AI for local development, with FAKE data only.
# Groq speaks the OpenAI API, so the call itself is shared with the OpenAI adapter
# (chat_completions.py); this file adds Groq's address and its environment gate.
# It refuses to start outside local/dev (NFR-7): Groq's free tier must never see real Customer
# data. The public demo runs OpenAI (openai_api.py); staging and production never run Groq.
from collections.abc import Sequence

import openai

from app.core.settings import get_settings
from app.modules.agent.adapters.chat_completions import chat_completion_reply
from app.modules.agent.ai import AI_MAX_TOKENS, AIConfigError, AIReply, ToolSpec, ToolStep, Turn, temperature_for

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
ALLOWED_ENVS = frozenset({"local", "dev"})


class GroqAI:
    def __init__(self, model_id: str, client: openai.OpenAI | None = None):
        settings = get_settings()
        # First, before anything else: a missing APP_ENV is "not allowed" too (fail closed).
        if settings.app_env not in ALLOWED_ENVS:
            raise AIConfigError("The Groq adapter runs only when APP_ENV is local or dev.")
        self.model_id = model_id
        self.max_output_tokens = AI_MAX_TOKENS["groq"]
        self.temperature = temperature_for(model_id)
        api_key = settings.groq_api_key.get_secret_value() if settings.groq_api_key else None
        # Without this check the openai SDK would take OPENAI_API_KEY and send it to Groq.
        if client is None and not api_key:
            raise AIConfigError("Set GROQ_API_KEY for AI_PROVIDER=groq.")
        # No auto-retry (AR-12). The time limit is set per call, in reply().
        self.client = client or openai.OpenAI(api_key=api_key, base_url=GROQ_BASE_URL, max_retries=0)

    def reply(
        self,
        system: str,
        turns: list[Turn],
        timeout_seconds: float,
        tools: Sequence[ToolSpec] = (),
        steps: Sequence[ToolStep] = (),
        may_call_tools: bool = True,
    ) -> AIReply:
        return chat_completion_reply(
            self.client,
            self.model_id,
            system,
            turns,
            timeout_seconds,
            self.max_output_tokens,
            temperature=self.temperature,
            tools=tools,
            steps=steps,
            may_call_tools=may_call_tools,
        )
